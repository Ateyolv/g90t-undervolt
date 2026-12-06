// SPDX-License-Identifier: MIT
#include "fixed_transport.h"
#include <inttypes.h>
#include <signal.h>
#include <stdarg.h>
#include <sys/file.h>
#include <time.h>

#define SECOND_NS INT64_C(1000000000)
#define SAMPLE_COUNT 60

_Static_assert(VSEL_REG == 0x20 && PMIC_ADDR == 0x1a && PMU_ADDR == 0x34, "fixed VDRAM1 target");
_Static_assert(BASELINE_RAW == 0xa5 && TARGET_RAW == 0xa3, "fixed BUCK2 selectors");
_Static_assert(BASELINE_UV == 1125000L && TARGET_UV == 1115000L, "fixed BUCK2 voltages");

static volatile sig_atomic_t stop_signal;
static void request_stop(int number) { stop_signal = number; }

struct observation {
    unsigned index;
    int64_t elapsed_ns;
    uint8_t raw;
    bool driver_valid;
    long driver_uv;
};
struct operations {
    void *opaque;
    int (*chip)(void *, uint8_t *);
    int (*raw)(void *, uint8_t *);
    int (*write_fixed)(void *, bool);
    int (*now)(void *, int64_t *);
    int (*wait_until)(void *, int64_t);
    int (*driver)(void *, long *);
    int (*record)(void *, const struct observation *);
    bool (*cancelled)(void *);
};
struct result {
    const char *reason, *recovery_reason;
    int lower_errno, restore_errno, guard_errno, final_errno;
    uint8_t chip, initial[2], target, last, final;
    bool initial_valid[2], target_valid, last_valid, final_valid;
    bool lower_attempted, lower_complete, restore_attempted, restore_complete;
    bool full_window, baseline_confirmed;
    unsigned samples, raw_counts[256], driver_missing, driver_differences;
    int64_t elapsed_ns;
};

/* A separate, single cleanup classification read is permitted after a failed
 * observation or uncertain lower write. It is not an observation retry: no
 * further low-voltage sampling resumes. Never retry either value write. */
static void guarded_restore(const struct operations *op, struct result *r)
{
    uint8_t raw;
    errno = 0;
    if (op->raw(op->opaque, &raw) < 0) {
        r->guard_errno = errno;
        r->recovery_reason = "RESTORE_GUARD_UNREADABLE_NO_VALUE_WRITE";
        return;
    }
    r->last = raw;
    r->last_valid = true;
    if (raw == BASELINE_RAW) {
        r->final = raw;
        r->final_valid = r->baseline_confirmed = true;
        r->recovery_reason = "BASELINE_ALREADY_OBSERVED_NO_RESTORE_WRITE";
        return;
    }
    if (raw != TARGET_RAW) {
        r->recovery_reason = "UNEXPECTED_RESTORE_GUARD_NO_OVERWRITE";
        return;
    }
    r->restore_attempted = true;
    errno = 0;
    r->restore_complete = op->write_fixed(op->opaque, true) == 0;
    if (!r->restore_complete) r->restore_errno = errno;
    /* Even an error return can follow an applied write. Classify exactly once;
     * a failed read or non-baseline value never causes a second restore write. */
    errno = 0;
    if (op->raw(op->opaque, &raw) < 0) {
        r->final_errno = errno;
        r->recovery_reason = "RESTORE_READBACK_UNKNOWN_NO_RETRY";
        return;
    }
    r->final = r->last = raw;
    r->final_valid = r->last_valid = true;
    r->baseline_confirmed = raw == BASELINE_RAW;
    if (!r->baseline_confirmed)
        r->recovery_reason = "RESTORE_SELECTOR_MISMATCH_NO_RETRY";
    else if (!r->restore_complete)
        r->recovery_reason = "RESTORE_TRANSFER_UNCERTAIN_BASELINE_OBSERVED";
    else
        r->recovery_reason = "RESTORE_TRANSFER_COMPLETE_BASELINE_OBSERVED";
}

static int result_code(const struct result *r)
{
    if (!r->lower_attempted && !r->restore_attempted)
        return r->baseline_confirmed ? 0 : 1;
    if (!r->baseline_confirmed)
        return 5;
    if (r->full_window && r->lower_complete &&
        (!r->restore_attempted || r->restore_complete))
        return 0;
    return 4;
}

/* All writes are the two constants in fixed_transport.h. No voltage, register,
 * bus, address, duration, retry count or sample rate comes from CLI input. */
static int run_observation(const struct operations *op, struct result *r)
{
    int64_t start, preflight, now;
    r->reason = "PREFLIGHT_FAILED_NO_VALUE_WRITE";
    if (op->chip(op->opaque, &r->chip) < 0 || r->chip != 0x53)
        return 1;
    for (unsigned i = 0; i < 2; ++i) {
        if (op->raw(op->opaque, &r->initial[i]) < 0)
            return 1;
        r->initial_valid[i] = true;
        if (r->initial[i] != BASELINE_RAW) {
            r->reason = "START_REQUIRES_RAW_0xa5_NO_VALUE_WRITE";
            return 1;
        }
    }
    if (op->now(op->opaque, &preflight) < 0 || preflight < 0 ||
        preflight > INT64_MAX - SAMPLE_COUNT * SECOND_NS || op->cancelled(op->opaque))
        return 1;
    r->lower_attempted = true;
    errno = 0;
    r->lower_complete = op->write_fixed(op->opaque, false) == 0;
    if (!r->lower_complete) {
        r->lower_errno = errno;
        r->reason = "LOWER_TRANSFER_UNCERTAIN_OBSERVATION_ABORTED";
        guarded_restore(op, r);
        return result_code(r);
    }
    if (op->raw(op->opaque, &r->target) < 0) {
        r->reason = "TARGET_READBACK_FAILED_OBSERVATION_ABORTED";
        guarded_restore(op, r);
        return result_code(r);
    }
    r->target_valid = r->last_valid = true;
    r->last = r->target;
    if (r->target == BASELINE_RAW) {
        r->final = BASELINE_RAW;
        r->final_valid = r->baseline_confirmed = true;
        r->reason = "TARGET_NOT_OBSERVED_BASELINE_ALREADY_PRESENT";
        return result_code(r);
    }
    if (r->target != TARGET_RAW) {
        r->reason = "UNEXPECTED_TARGET_SELECTOR_NO_OVERWRITE";
        return result_code(r);
    }
    if (op->now(op->opaque, &start) < 0 || start < preflight ||
        start > INT64_MAX - SAMPLE_COUNT * SECOND_NS) {
        r->reason = "CLOCK_FAILED_AFTER_LOWER";
        guarded_restore(op, r);
        return result_code(r);
    }
    r->reason = "OBSERVATION_INTERRUPTED";
    for (unsigned i = 1; i <= SAMPLE_COUNT; ++i) {
        if (op->cancelled(op->opaque))
            goto cleanup;
        const int64_t deadline = start + (int64_t)i * SECOND_NS;
        if (op->wait_until(op->opaque, deadline) != 0 || op->cancelled(op->opaque))
            goto cleanup;
        uint8_t raw;
        if (op->raw(op->opaque, &raw) < 0) {
            r->reason = "SAMPLE_READ_FAILED_OBSERVATION_ABORTED";
            goto cleanup;
        }
        r->last = raw;
        r->last_valid = true;
        if (raw != TARGET_RAW) {
            r->reason = "SELECTOR_CHANGED_NO_OVERWRITE";
            if (raw == BASELINE_RAW) {
                r->final = raw;
                r->final_valid = r->baseline_confirmed = true;
                r->reason = "BASELINE_REAPPEARED_STOPPED_EARLY";
            }
            /* A changed selector revokes this run's restore-write eligibility. */
            return result_code(r);
        }
        if (op->now(op->opaque, &now) < 0 || now < deadline ||
            now - start < r->elapsed_ns) {
            r->reason = "SAMPLE_CLOCK_FAILED_OBSERVATION_ABORTED";
            goto cleanup;
        }
        r->elapsed_ns = now - start;
        struct observation row = {.index = i, .elapsed_ns = r->elapsed_ns, .raw = raw};
        row.driver_valid = op->driver(op->opaque, &row.driver_uv) == 0;
        ++r->samples;
        ++r->raw_counts[raw];
        if (!row.driver_valid)
            ++r->driver_missing;
        else if (raw == TARGET_RAW && row.driver_uv != TARGET_UV)
            ++r->driver_differences;
        const bool logged = op->record(op->opaque, &row) == 0;
        if (!logged) {
            r->reason = "SAMPLE_LOG_FAILED_OBSERVATION_ABORTED";
            goto cleanup;
        }
        /* Slow or blocked I/O must not cause a burst of catch-up samples. */
        if (op->now(op->opaque, &now) < 0 || now < start || now - start < r->elapsed_ns) {
            r->reason = "POST_SAMPLE_CLOCK_FAILED";
            goto cleanup;
        }
        if (i < SAMPLE_COUNT && now >= start + (int64_t)(i + 1) * SECOND_NS) {
            r->reason = "MISSED_SAMPLE_DEADLINE_NO_CATCH_UP";
            goto cleanup;
        }
    }
    r->full_window = true;
    r->reason = "FULL_60S_WINDOW_COMPLETED";
cleanup:
    guarded_restore(op, r);
    return result_code(r);
}

struct live {
    int fd;
    const char *voltage_path;
    FILE *log, *csv;
};
static int live_chip(void *p, uint8_t *v) { return read_pmu_info(((struct live *)p)->fd, v); }
static int live_raw(void *p, uint8_t *v) { return read_vdram1(((struct live *)p)->fd, v); }
static int live_write(void *p, bool restore) { return write_vdram1_fixed(((struct live *)p)->fd, restore); }
static int live_driver(void *p, long *v) { return read_number(((struct live *)p)->voltage_path, v); }
static bool live_cancelled(void *p) { (void)p; return stop_signal != 0; }
static int live_now(void *p, int64_t *v)
{
    (void)p;
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) < 0)
        return -1;
    *v = (int64_t)t.tv_sec * SECOND_NS + t.tv_nsec;
    return 0;
}
static int live_wait(void *p, int64_t deadline)
{
    (void)p;
    const struct timespec t = {.tv_sec = deadline / SECOND_NS, .tv_nsec = deadline % SECOND_NS};
    return clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL);
}
static long selector_uv(uint8_t raw)
{
    /* BUCK2 uses a binary selector; LDO6/7 decimal-nibble encoding does not apply. */
    return raw <= 200u ? 300000L + (long)raw * 5000L : -1;
}
static int live_record(void *p, const struct observation *row)
{
    struct live *l = p;
    long uv = selector_uv(row->raw);
    int64_t ms = row->elapsed_ns / 1000000;
    bool ok = fprintf(l->csv, "%u,%" PRId64 ",0x%02x,%ld,%s,%ld\n", row->index, ms,
                      row->raw, uv, row->driver_valid ? "yes" : "no",
                      row->driver_valid ? row->driver_uv : -1L) >= 0;
    ok = fflush(l->csv) == 0 && ok;
    if (fprintf(l->log, "sample=%u elapsed_ms=%" PRId64 " raw=0x%02x selector_uV=%ld driver_valid=%s driver_uV=%ld\n",
                row->index, ms, row->raw, uv, row->driver_valid ? "yes" : "no",
                row->driver_valid ? row->driver_uv : -1L) < 0 || fflush(l->log) != 0)
        ok = false;
    if (printf("sample=%u elapsed_ms=%" PRId64 " raw=0x%02x selector_uV=%ld driver_uV=%ld\n",
               row->index, ms, row->raw, uv, row->driver_valid ? row->driver_uv : -1L) < 0 || fflush(stdout) != 0)
        ok = false;
    return ok ? 0 : -1;
}
static bool report_one(FILE *f, const struct result *r, int rc)
{
    fprintf(f, "reason=%s\nrecovery_reason=%s\nexit_code=%d chip_info=0x%02x signal=%d\n", r->reason,
            r->recovery_reason ? r->recovery_reason : "NOT_ENTERED", rc, r->chip, (int)stop_signal);
    fprintf(f, "lower_errno=%d restore_errno=%d guard_errno=%d final_errno=%d\n",
            r->lower_errno, r->restore_errno, r->guard_errno, r->final_errno);
    for (unsigned i = 0; i < 2; ++i)
        if (r->initial_valid[i]) fprintf(f, "initial_raw_%u=0x%02x\n", i + 1, r->initial[i]);
    fprintf(f, "lower_attempted=%s lower_reported_complete=%s\nrestore_attempted=%s restore_reported_complete=%s\n",
            r->lower_attempted ? "yes" : "no", r->lower_complete ? "yes" : "no",
            r->restore_attempted ? "yes" : "no", r->restore_complete ? "yes" : "no");
    if (r->target_valid) fprintf(f, "target_readback_raw=0x%02x\n", r->target);
    fprintf(f, "valid_samples=%u observation_elapsed_ms=%" PRId64 " full_60s_window=%s\n",
            r->samples, r->elapsed_ns / 1000000, r->full_window ? "yes" : "no");
    for (unsigned i = 0; i < 256; ++i)
        if (r->raw_counts[i]) fprintf(f, "raw=0x%02x selector_uV=%ld samples=%u\n", i, selector_uv((uint8_t)i), r->raw_counts[i]);
    fprintf(f, "driver_difference_samples=%u driver_unavailable_samples=%u\n", r->driver_differences, r->driver_missing);
    if (r->last_valid) fprintf(f, "last_observed_raw=0x%02x\n", r->last);
    if (r->final_valid) fprintf(f, "final_readback_raw=0x%02x\n", r->final);
    fprintf(f, "baseline_1125_selector_confirmed=%s\nRESULT=%s\n", r->baseline_confirmed ? "yes" : "NO",
            rc == 0 ? "COMPLETED_BASELINE_1125_RAW_CONFIRMED" :
            r->baseline_confirmed ? "STOPPED_BASELINE_1125_RAW_CONFIRMED" :
            r->lower_attempted || r->restore_attempted ? "BASELINE_NOT_CONFIRMED_DO_NOT_RERUN" : "ABORTED_NO_VALUE_WRITE");
    fputs("Selector settings only, not measured voltage or proof of memory/data stability.\n", f);
    const bool flushed = fflush(f) == 0;
    return flushed && !ferror(f);
}
static FILE *new_file(int directory, const char *name)
{
    int fd = openat(directory, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return NULL;
    FILE *f = fdopen(fd, "w");
    if (!f) close(fd);
    return f;
}
static int run_live(const char *directory, bool restore_only)
{
    if (geteuid() != 0) { fputs("Use your existing Android root terminal.\n", stderr); return 1; }
    struct live l = {.fd = -1};
    int dir = open(directory, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (dir < 0) { perror("Open result directory"); return 1; }
    l.log = new_file(dir, "run.log");
    l.csv = new_file(dir, "samples.csv");
    FILE *summary = new_file(dir, "summary.txt");
    close(dir);
    if (!l.log || !l.csv || !summary) {
        perror("Create exclusive output files; no hardware access");
        if (l.log) fclose(l.log);
        if (l.csv) fclose(l.csv);
        if (summary) fclose(summary);
        return 1;
    }
    int rc = 1, lockfd = -1;
    struct result r = {.reason = "HOST_PREFLIGHT_FAILED_NO_VALUE_WRITE"};
    char path[PATH_MAX] = {0};
    struct stat st;
    lockfd = open("/data/local/tmp/mt6360-vdram2-hold590-r2.lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (lockfd < 0 || fstat(lockfd, &st) < 0 || !S_ISREG(st.st_mode) || st.st_uid != 0 || st.st_nlink != 1 ||
        flock(lockfd, LOCK_EX | LOCK_NB) < 0) {
        fputs("Cannot acquire regular root-owned shared MT6360 experiment lock; no value-write.\n", stderr);
        goto done;
    }
    if (check_driver(CLIENT_DIR "/driver", "mt6360_pmic") < 0 ||
        check_driver("/sys/bus/i2c/devices/5-0034/driver", "mt6360_pmu") < 0 ||
        find_vdram1(path, sizeof(path)) < 0)
        goto done;
    l.voltage_path = path;
    l.fd = open(BUS_DEVICE, O_RDWR | O_CLOEXEC);
    unsigned long funcs = 0;
    if (l.fd < 0 || fstat(l.fd, &st) < 0 || !S_ISCHR(st.st_mode) || major(st.st_rdev) != 89u || minor(st.st_rdev) != 5u ||
        ioctl(l.fd, I2C_FUNCS, &funcs) < 0 || !(funcs & I2C_FUNC_I2C))
        goto done;
    struct sigaction action = {.sa_handler = request_stop};
    sigemptyset(&action.sa_mask);
    const int signals[] = {SIGINT, SIGTERM, SIGHUP, SIGQUIT};
    for (size_t i = 0; i < sizeof(signals) / sizeof(signals[0]); ++i)
        if (sigaction(signals[i], &action, NULL) < 0) goto done;
    struct sigaction ignore = {.sa_handler = SIG_IGN};
    sigemptyset(&ignore.sa_mask);
    if (sigaction(SIGPIPE, &ignore, NULL) < 0) goto done;
    if (fprintf(l.csv, "sample,elapsed_ms,raw,selector_uV,driver_valid,driver_uV\n") < 0 || fflush(l.csv) != 0 ||
        fprintf(l.log, "Explicit %s; fixed bus5/0x1a/reg0x20; rawa3/a5 only.\n",
                restore_only ? "guarded restore" : "1125->1115, observe 60s, guarded restore1125") < 0 || fflush(l.log) != 0 ||
        printf("%s\nA hang, power loss, SIGKILL or bus failure can prevent restoration.\n",
               restore_only ? "ONE guarded restore1115->1125 requested." : "1125->1115 mV; 60 seconds observation; guarded restore1125.") < 0 || fflush(stdout) != 0)
        goto done;
    const struct operations op = {&l, live_chip, live_raw, live_write, live_now, live_wait, live_driver, live_record, live_cancelled};
    if (!restore_only) {
        rc = run_observation(&op, &r);
    } else {
        r.reason = "RESTORE_PREFLIGHT_FAILED_NO_VALUE_WRITE";
        if (op.chip(op.opaque, &r.chip) < 0 || r.chip != 0x53) goto done;
        for (unsigned i = 0; i < 2; ++i) {
            if (op.raw(op.opaque, &r.initial[i]) < 0) goto done;
            r.initial_valid[i] = true;
            if (r.initial[i] != TARGET_RAW && r.initial[i] != BASELINE_RAW) goto done;
        }
        if (r.initial[0] != r.initial[1] || op.cancelled(op.opaque)) goto done;
        r.reason = "EXPLICIT_RESTORE_REQUEST";
        if (r.initial[1] == BASELINE_RAW) {
            r.final = r.last = BASELINE_RAW;
            r.final_valid = r.last_valid = r.baseline_confirmed = true;
            r.recovery_reason = "BASELINE_ALREADY_OBSERVED_NO_RESTORE_WRITE";
        } else {
            guarded_restore(&op, &r);
        }
        rc = r.baseline_confirmed ? (r.restore_attempted && !r.restore_complete ? 4 : 0) : 5;
    }
done:
    bool reports_ok = report_one(stdout, &r, rc);
    if (!report_one(l.log, &r, rc)) reports_ok = false;
    if (!report_one(summary, &r, rc)) reports_ok = false;
    if (l.fd >= 0) close(l.fd);
    if (lockfd >= 0) close(lockfd);
    if (fclose(l.csv) != 0) reports_ok = false;
    if (fclose(l.log) != 0) reports_ok = false;
    if (fclose(summary) != 0) reports_ok = false;
    if (!reports_ok) {
        fputs("FINAL_REPORT_IO_FAILED: restoration classification above is unchanged; result files may be incomplete.\n", stderr);
        if (rc == 0) rc = 4;
    }
    return rc;
}
static int software_test(void)
{
    const uint8_t vector[] = "123456789", read[] = {0x35, 0x20, 0xa5};
    if (crc8(vector, 9) != 0xf4 || crc8(read, sizeof(read)) != 0xfd ||
        selector_uv(BASELINE_RAW) != BASELINE_UV || selector_uv(TARGET_RAW) != TARGET_UV ||
        BASELINE_UV - TARGET_UV != 10000L || selector_uv(0xff) != -1)
        return 1;
    puts("SELF_TEST_OK: pure software CRC/encoding; no device access.");
    return 0;
}
static void help(const char *name)
{
    printf("Usage: %s --self-test | --help\n", name);
    puts("  --observe-1115-60s-restore-1125 NEW_RESULT_DIRECTORY");
    puts("  --restore-1125-from-1115 NEW_RESULT_DIRECTORY");
    puts("Default/help/self-test never access hardware. Explicit modes require existing Android root terminal.");
    puts("Only fixed bus5, PMIC0x1a/reg0x20, PMU0x34/info0x53, raw0xa3/0xa5.");
    puts("At most one lower write and one restore write. Driver voltage is metadata, never a restore gate.");
    puts("Observation errors stop sampling; one cleanup status read may permit a guarded restore.");
    puts("Unknown/unexpected raw is never overwritten. A hang/SIGKILL/bus failure may leave voltage altered.");
}
int main(int argc, char **argv)
{
    if (argc == 1 || (argc == 2 && !strcmp(argv[1], "--help"))) { help(argv[0]); return 0; }
    if (argc == 2 && !strcmp(argv[1], "--self-test")) return software_test();
    if (argc == 3 && !strcmp(argv[1], "--observe-1115-60s-restore-1125")) return run_live(argv[2], false);
    if (argc == 3 && !strcmp(argv[1], "--restore-1125-from-1115")) return run_live(argv[2], true);
    help(argv[0]);
    return 2;
}
