/* Fixed VDRAM1/BUCK2 transport adapted from previously tested MT6360 helpers. SPDX-License-Identifier: MIT */
// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/i2c-dev.h>
#include <linux/i2c.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define BUS_DEVICE "/dev/i2c-5"
#define CLIENT_DIR "/sys/bus/i2c/devices/5-001a"
#define REGULATOR_DIR CLIENT_DIR "/regulator"
#define PMIC_ADDR 0x1a
#define PMU_ADDR 0x34
#define VSEL_REG 0x20
#define BASELINE_RAW 0xa5
#define BASELINE_UV 1125000L
#define TARGET_RAW 0xa3
#define TARGET_UV 1115000L

static uint8_t crc8(const uint8_t *data, size_t count)
{
    uint8_t crc = 0;
    for (size_t i = 0; i < count; ++i) {
        crc ^= data[i];
        for (unsigned int b = 0; b < 8; ++b)
            crc = (uint8_t)(((unsigned int)crc << 1) ^ ((crc & 0x80u) ? 7u : 0u));
    }
    return crc;
}

static int check_driver(const char *link, const char *expected)
{
    char resolved[PATH_MAX];
    if (!realpath(link, resolved)) {
        perror("Cannot resolve required driver binding");
        return -1;
    }
    const char *base = strrchr(resolved, '/');
    if (!base || strcmp(base + 1, expected) != 0) {
        fprintf(stderr, "Unexpected driver: %s\n", resolved);
        return -1;
    }
    return 0;
}

static int read_text(const char *path, char *buf, size_t capacity)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    ssize_t n = read(fd, buf, capacity - 1);
    int saved = errno;
    close(fd);
    if (n <= 0 || (size_t)n == capacity - 1) {
        errno = n < 0 ? saved : EIO;
        return -1;
    }
    buf[n] = '\0';
    buf[strcspn(buf, "\r\n")] = '\0';
    return 0;
}

static int read_number(const char *path, long *value)
{
    char text[64], *end;
    if (read_text(path, text, sizeof(text)) < 0)
        return -1;
    errno = 0;
    long n = strtol(text, &end, 10);
    if (errno || end == text || *end || n <= 0) {
        errno = EINVAL;
        return -1;
    }
    *value = n;
    return 0;
}

static int find_vdram1(char *voltage_path, size_t capacity)
{
    DIR *dir = opendir(REGULATOR_DIR);
    if (!dir)
        return -1;
    struct dirent *entry;
    bool found = false;
    int result = -1;
    for (;;) {
        errno = 0;
        entry = readdir(dir);
        if (!entry) {
            if (!errno && found)
                result = 0;
            break;
        }
        if (strncmp(entry->d_name, "regulator.", 10) != 0)
            continue;
        char path[PATH_MAX], name[80];
        int n = snprintf(path, sizeof(path), "%s/%s/name", REGULATOR_DIR, entry->d_name);
        if (n < 0 || (size_t)n >= sizeof(path) || read_text(path, name, sizeof(name)) < 0)
            break;
        if (strcmp(name, "VDRAM1") != 0)
            continue;
        if (found)
            break;
        found = true;
        n = snprintf(voltage_path, capacity, "%s/%s/microvolts", REGULATOR_DIR, entry->d_name);
        if (n < 0 || (size_t)n >= capacity)
            break;
        const char *attributes[] = {"min_microvolts", "max_microvolts"};
        const long expected[] = {300000L, 1300000L};
        bool matches = true;
        for (size_t i = 0; i < 2; ++i) {
            long value = 0;
            n = snprintf(path, sizeof(path), "%s/%s/%s", REGULATOR_DIR, entry->d_name, attributes[i]);
            if (n < 0 || (size_t)n >= sizeof(path) || read_number(path, &value) < 0 || value != expected[i]) {
                matches = false;
                break;
            }
        }
        if (!matches)
            break;
    }
    closedir(dir);
    if (result < 0)
        fputs("Cannot uniquely identify VDRAM1 with the observed constraints.\n", stderr);
    return result;
}

static int read_pmu_info(int fd, uint8_t *value)
{
    uint8_t command = 0, data = 0;
    struct i2c_msg messages[2] = {
        {.addr = PMU_ADDR, .flags = 0, .len = 1, .buf = &command},
        {.addr = PMU_ADDR, .flags = I2C_M_RD, .len = 1, .buf = &data},
    };
    struct i2c_rdwr_ioctl_data transfer = {.msgs = messages, .nmsgs = 2};
    int rc = ioctl(fd, I2C_RDWR, &transfer);
    if (rc != 2) {
        if (rc >= 0)
            errno = EIO;
        return -1;
    }
    *value = data;
    return 0;
}

static int read_vdram1(int fd, uint8_t *value)
{
    uint8_t command = VSEL_REG, data[2] = {0};
    struct i2c_msg messages[2] = {
        {.addr = PMIC_ADDR, .flags = 0, .len = 1, .buf = &command},
        {.addr = PMIC_ADDR, .flags = I2C_M_RD, .len = 2, .buf = data},
    };
    struct i2c_rdwr_ioctl_data transfer = {.msgs = messages, .nmsgs = 2};
    int rc = ioctl(fd, I2C_RDWR, &transfer);
    if (rc != 2) {
        if (rc >= 0)
            errno = EIO;
        return -1;
    }
    const uint8_t covered[] = {(PMIC_ADDR << 1) | 1, VSEL_REG, data[0]};
    if (crc8(covered, sizeof(covered)) != data[1]) {
        errno = EBADMSG;
        return -1;
    }
    *value = data[0];
    return 0;
}
static int write_vdram1_fixed(int fd, bool restore)
{
    /* Only these two values can be emitted; neither comes from user input. */
    const uint8_t raw = restore ? BASELINE_RAW : TARGET_RAW;
    const uint8_t covered[] = {PMIC_ADDR << 1, VSEL_REG, raw};
    uint8_t packet[] = {VSEL_REG, raw, crc8(covered, sizeof(covered)), 0};
    /* Final zero reproduces the reference driver's len+2 block payload. */
    struct i2c_msg message = {.addr = PMIC_ADDR, .flags = 0, .len = sizeof(packet), .buf = packet};
    struct i2c_rdwr_ioctl_data transfer = {.msgs = &message, .nmsgs = 1};
    int rc = ioctl(fd, I2C_RDWR, &transfer);
    if (rc != 1) {
        if (rc >= 0)
            errno = EIO;
        return -1;
    }
    return 0;
}
