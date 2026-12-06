#define main production_main
#include "observe1115.c"
#undef main

#include <stdarg.h>

static volatile unsigned long checks;
static unsigned long cases_run;
static int failures;

static void check_impl(bool ok, const char *expr, const char *file, int line)
{
    ++checks;
    if (!ok) {
        fprintf(stderr, "FAIL %s:%d: %s\n", file, line, expr);
        ++failures;
    }
}
#define CHECK(x) check_impl((x), #x, __FILE__, __LINE__)

struct sim {
    unsigned raw_calls, sample_raw_calls, writes, lower_writes, restore_writes;
    unsigned chip_calls, now_calls, wait_calls, driver_calls, record_calls;
    unsigned cancel_calls, raw_success;
    uint8_t raw_trace[80], write_trace[4];
    int chip_rc, raw_fail_call, target_fail, sample_fail_at;
    int log_fail_at, wait_fail_at, cancel_at, now_fail_call;
    int initial_raw[2], target_raw_override, sample_override_at;
    int sample_override_raw, guard_override_raw;
    int raw_override_call, raw_override_value;
    bool lower_apply, restore_apply, late_record, sample_pending;
    int lower_rc, restore_rc, driver_mode;
    uint8_t voltage;
    int64_t clock_ns, start_ns;
    int64_t deadlines[64];
};

static int sim_chip(void *opaque, uint8_t *value)
{
    struct sim *s = opaque;
    ++s->chip_calls;
    if (s->chip_rc < 0) return -1;
    *value = s->chip_rc ? (uint8_t)s->chip_rc : 0x53;
    return 0;
}

static int sim_raw_value(struct sim *s, uint8_t *value, uint8_t raw)
{
    *value = raw;
    if (s->raw_success < sizeof(s->raw_trace)) s->raw_trace[s->raw_success++] = raw;
    return 0;
}

static int sim_raw(void *opaque, uint8_t *value)
{
    struct sim *s = opaque;
    ++s->raw_calls;
    if ((int)s->raw_calls == s->raw_fail_call) return -1;
    if ((int)s->raw_calls == s->raw_override_call)
        return sim_raw_value(s, value, (uint8_t)s->raw_override_value);
    if (s->raw_calls <= 2) {
        return sim_raw_value(s, value, (uint8_t)s->initial_raw[s->raw_calls - 1]);
    }
    if (s->raw_calls == 3) {
        if (s->target_fail) return -1;
        return sim_raw_value(s, value, (uint8_t)(s->target_raw_override >= 0 ? s->target_raw_override : s->voltage));
    }
    if (s->sample_pending) {
        s->sample_pending = false;
        ++s->sample_raw_calls;
        if ((int)s->sample_raw_calls == s->sample_fail_at) return -1;
        if ((int)s->sample_raw_calls == s->sample_override_at) {
            return sim_raw_value(s, value, (uint8_t)s->sample_override_raw);
        }
        return sim_raw_value(s, value, s->voltage);
    }
    /* Override only the cleanup guard, not the final post-restore readback. */
    if (s->guard_override_raw >= 0 && s->restore_writes == 0)
        return sim_raw_value(s, value, (uint8_t)s->guard_override_raw);
    return sim_raw_value(s, value, s->voltage);
}

static int sim_write(void *opaque, bool restore)
{
    struct sim *s = opaque;
    ++s->writes;
    if (s->writes <= sizeof(s->write_trace))
        s->write_trace[s->writes - 1] = restore ? BASELINE_RAW : TARGET_RAW;
    if (restore) {
        ++s->restore_writes;
        if (s->restore_apply) s->voltage = BASELINE_RAW;
        return s->restore_rc;
    }
    ++s->lower_writes;
    if (s->lower_apply) s->voltage = TARGET_RAW;
    return s->lower_rc;
}

static int sim_now(void *opaque, int64_t *value)
{
    struct sim *s = opaque;
    ++s->now_calls;
    if ((int)s->now_calls == s->now_fail_call) return -1;
    *value = s->clock_ns;
    return 0;
}

static int sim_wait(void *opaque, int64_t deadline)
{
    struct sim *s = opaque;
    ++s->wait_calls;
    if (s->wait_calls < sizeof(s->deadlines) / sizeof(s->deadlines[0]))
        s->deadlines[s->wait_calls] = deadline;
    if ((int)s->wait_calls == s->wait_fail_at) return -1;
    s->clock_ns = deadline;
    s->sample_pending = true;
    return 0;
}

static int sim_driver(void *opaque, long *value)
{
    struct sim *s = opaque;
    ++s->driver_calls;
    if (s->driver_mode == 2) return -1;
    *value = s->driver_mode == 1 ? BASELINE_UV : TARGET_UV;
    return 0;
}

static int sim_record(void *opaque, const struct observation *row)
{
    struct sim *s = opaque;
    ++s->record_calls;
    if (s->late_record && row->index == 1) s->clock_ns += SECOND_NS;
    return (int)row->index == s->log_fail_at ? -1 : 0;
}

static bool sim_cancelled(void *opaque)
{
    struct sim *s = opaque;
    ++s->cancel_calls;
    return (int)s->cancel_calls == s->cancel_at;
}

static struct sim sim_default(void)
{
    struct sim s;
    memset(&s, 0, sizeof(s));
    s.initial_raw[0] = BASELINE_RAW;
    s.initial_raw[1] = BASELINE_RAW;
    s.target_raw_override = -1;
    s.sample_override_at = -1;
    s.guard_override_raw = -1;
    s.lower_apply = true;
    s.restore_apply = true;
    s.voltage = BASELINE_RAW;
    s.start_ns = 100 * SECOND_NS;
    s.clock_ns = s.start_ns;
    return s;
}

static struct operations sim_ops(struct sim *s)
{
    return (struct operations){s, sim_chip, sim_raw, sim_write, sim_now,
                               sim_wait, sim_driver, sim_record, sim_cancelled};
}

static struct result run_sim(struct sim *s, int *rc)
{
    struct operations op = sim_ops(s);
    struct result r = {0};
    *rc = run_observation(&op, &r);
    ++cases_run;
    return r;
}

static uint8_t ref_crc(const uint8_t *p, size_t n)
{
    uint8_t crc = 0;
    for (size_t i = 0; i < n; ++i) {
        crc = (uint8_t)(crc ^ p[i]);
        for (unsigned bit = 0; bit < 8; ++bit) {
            const unsigned top = (unsigned)(crc & 0x80u);
            crc = (uint8_t)(crc << 1);
            if (top) crc = (uint8_t)(crc ^ 0x07u);
        }
    }
    return crc;
}

static enum { IO_NONE, IO_PMU, IO_READ, IO_WRITE } io_mode;
static int io_rc = -999;
static uint8_t io_raw, io_chip;
static bool io_bad_crc;
static volatile unsigned io_calls;
static uint8_t io_written_raw;

int __wrap_ioctl(int fd, unsigned long request, ...)
{
    va_list ap;
    va_start(ap, request);
    struct i2c_rdwr_ioctl_data *x = va_arg(ap, struct i2c_rdwr_ioctl_data *);
    va_end(ap);
    ++io_calls;
    CHECK(fd == 77);
    CHECK(request == I2C_RDWR);
    if (!x) { CHECK(false); return -1; }
    if (io_mode == IO_PMU) {
        CHECK(x->nmsgs == 2);
        if (x->nmsgs == 2) {
            CHECK(x->msgs[0].addr == PMU_ADDR && x->msgs[0].flags == 0 && x->msgs[0].len == 1);
            CHECK(x->msgs[0].buf[0] == 0x00);
            CHECK(x->msgs[1].addr == PMU_ADDR && x->msgs[1].flags == I2C_M_RD && x->msgs[1].len == 1);
            x->msgs[1].buf[0] = io_chip;
        }
    } else if (io_mode == IO_READ) {
        CHECK(x->nmsgs == 2);
        if (x->nmsgs == 2) {
            CHECK(x->msgs[0].addr == PMIC_ADDR && x->msgs[0].flags == 0 && x->msgs[0].len == 1);
            CHECK(x->msgs[0].buf[0] == VSEL_REG);
            CHECK(x->msgs[1].addr == PMIC_ADDR && x->msgs[1].flags == I2C_M_RD && x->msgs[1].len == 2);
            const uint8_t covered[] = {(PMIC_ADDR << 1) | 1, VSEL_REG, io_raw};
            x->msgs[1].buf[0] = io_raw;
            x->msgs[1].buf[1] = (uint8_t)(ref_crc(covered, sizeof(covered)) ^ (io_bad_crc ? 1u : 0u));
        }
    } else if (io_mode == IO_WRITE) {
        CHECK(x->nmsgs == 1);
        if (x->nmsgs == 1) {
            CHECK(x->msgs[0].addr == PMIC_ADDR && x->msgs[0].flags == 0 && x->msgs[0].len == 4);
            CHECK(x->msgs[0].buf[0] == VSEL_REG);
            io_written_raw = x->msgs[0].buf[1];
            CHECK(io_written_raw == TARGET_RAW || io_written_raw == BASELINE_RAW);
            const uint8_t covered[] = {PMIC_ADDR << 1, VSEL_REG, io_written_raw};
            CHECK(x->msgs[0].buf[2] == ref_crc(covered, sizeof(covered)));
            CHECK(x->msgs[0].buf[3] == 0x00);
        }
    } else {
        CHECK(false);
        return -1;
    }
    return io_rc == -999 ? (io_mode == IO_WRITE ? 1 : 2) : io_rc;
}

static void test_transport(void)
{
    CHECK(VSEL_REG == 0x20 && PMIC_ADDR == 0x1a && PMU_ADDR == 0x34);
    CHECK(BASELINE_RAW == 0xa5 && TARGET_RAW == 0xa3);
    CHECK(BASELINE_UV == 1125000L && TARGET_UV == 1115000L);
    const uint8_t known_baseline[] = {0x35, 0x20, 0xa5};
    CHECK(ref_crc(known_baseline, sizeof(known_baseline)) == 0xfd);
    for (unsigned raw = 0; raw < 256; ++raw) {
        long expected = raw <= 200 ? 300000L + (long)raw * 5000L : -1;
        CHECK(selector_uv((uint8_t)raw) == expected);
    }
    CHECK(selector_uv(0xa3) == 1115000L && selector_uv(0xa5) == 1125000L);
    CHECK(selector_uv(0xc8) == 1300000L && selector_uv(0xc9) == -1);
    uint8_t value = 0;
    io_mode = IO_PMU; io_chip = 0x53; io_rc = -999; io_calls = 0;
    int pmu_rc = read_pmu_info(77, &value);
    if (pmu_rc != 0 || value != 0x53 || io_calls != 1) fprintf(stderr, "DBG PMU rc=%d val=%02x calls=%u errno=%d\\n", pmu_rc, value, io_calls, errno);
    CHECK(pmu_rc == 0 && value == 0x53 && io_calls == 1);
    io_rc = 1;
    CHECK(read_pmu_info(77, &value) < 0);
    io_rc = -999; io_calls = 0;
    io_mode = IO_READ; io_bad_crc = false;
    for (unsigned raw = 0; raw < 256; ++raw) {
        io_raw = (uint8_t)raw;
        CHECK(read_vdram1(77, &value) == 0);
        CHECK(value == (uint8_t)raw);
    }
    io_raw = BASELINE_RAW; io_bad_crc = true;
    CHECK(read_vdram1(77, &value) < 0 && errno == EBADMSG);
    io_bad_crc = false; io_rc = 1;
    CHECK(read_vdram1(77, &value) < 0);
    io_rc = -999; io_mode = IO_WRITE;
    CHECK(write_vdram1_fixed(77, false) == 0 && io_written_raw == TARGET_RAW);
    CHECK(write_vdram1_fixed(77, true) == 0 && io_written_raw == BASELINE_RAW);
    io_rc = 0;
    CHECK(write_vdram1_fixed(77, false) < 0);
    ++cases_run;
}

static void test_basic_scenarios(void)
{
    int rc;
    struct sim s = sim_default();
    s.initial_raw[1] = TARGET_RAW;
    struct result r = run_sim(&s, &rc);
    CHECK(rc == 1 && !r.lower_attempted && s.writes == 0 && s.raw_calls == 2);

    s = sim_default(); s.initial_raw[0] = -1;
    r = run_sim(&s, &rc);
    CHECK(rc == 1 && !r.lower_attempted && s.writes == 0);

    s = sim_default(); s.chip_rc = 0x52;
    r = run_sim(&s, &rc);
    CHECK(rc == 1 && s.raw_calls == 0 && s.writes == 0 && !r.lower_attempted);

    s = sim_default(); s.chip_rc = -1;
    r = run_sim(&s, &rc);
    CHECK(rc == 1 && s.raw_calls == 0 && s.writes == 0);

    s = sim_default(); s.target_fail = 1;
    r = run_sim(&s, &rc);
    CHECK(r.lower_attempted && s.lower_writes == 1 && s.restore_writes == 1);
    CHECK(r.baseline_confirmed && !r.full_window && s.sample_raw_calls == 0);

    s = sim_default(); s.lower_rc = -1;
    r = run_sim(&s, &rc);
    CHECK(r.lower_attempted && !r.lower_complete && s.lower_writes == 1);
    CHECK(r.restore_attempted && r.baseline_confirmed && s.restore_writes == 1 && s.sample_raw_calls == 0);

    s = sim_default(); s.lower_rc = -1; s.lower_apply = false;
    r = run_sim(&s, &rc);
    CHECK(!r.restore_attempted && r.baseline_confirmed && s.restore_writes == 0 && s.lower_writes == 1);

    s = sim_default(); s.target_raw_override = BASELINE_RAW;
    r = run_sim(&s, &rc);
    CHECK(r.baseline_confirmed && !r.restore_attempted && !r.full_window && s.restore_writes == 0);

    s = sim_default(); s.target_raw_override = 0x0a;
    r = run_sim(&s, &rc);
    CHECK(!r.baseline_confirmed && !r.restore_attempted && s.writes == 1 && s.sample_raw_calls == 0);

    s = sim_default(); s.guard_override_raw = 0x0a; s.target_fail = 1;
    r = run_sim(&s, &rc);
    CHECK(!r.restore_attempted && !r.baseline_confirmed && s.restore_writes == 0);

    s = sim_default(); s.target_fail = 1; s.raw_fail_call = 4;
    r = run_sim(&s, &rc);
    CHECK(!r.restore_attempted && !r.baseline_confirmed && s.restore_writes == 0);

    s = sim_default(); s.target_fail = 1; s.restore_rc = -1;
    r = run_sim(&s, &rc);
    CHECK(r.restore_attempted && !r.restore_complete && r.baseline_confirmed);
    CHECK(r.recovery_reason && strcmp(r.recovery_reason, "RESTORE_TRANSFER_UNCERTAIN_BASELINE_OBSERVED") == 0);

    s = sim_default(); s.target_fail = 1; s.restore_apply = false;
    r = run_sim(&s, &rc);
    CHECK(r.restore_attempted && !r.baseline_confirmed && s.restore_writes == 1);

    s = sim_default(); s.target_fail = 1; s.guard_override_raw = TARGET_RAW; s.restore_apply = false;
    s.restore_rc = -1;
    r = run_sim(&s, &rc);
    CHECK(!r.baseline_confirmed && s.restore_writes == 1);

    s = sim_default(); s.guard_override_raw = TARGET_RAW;
    r = run_sim(&s, &rc);
    CHECK(r.full_window && r.samples == 60 && s.restore_writes == 1 && r.baseline_confirmed);
    CHECK(r.driver_differences == 0 && r.driver_missing == 0);

    s = sim_default(); s.driver_mode = 2;
    r = run_sim(&s, &rc);
    CHECK(r.full_window && r.samples == 60 && r.driver_missing == 60 && r.baseline_confirmed);

    s = sim_default(); s.driver_mode = 1;
    r = run_sim(&s, &rc);
    CHECK(r.full_window && r.samples == 60 && r.driver_differences == 60 && r.baseline_confirmed);

    s = sim_default(); s.driver_mode = 0;
    r = run_sim(&s, &rc);
    CHECK(r.full_window && r.samples == 60 && r.driver_differences == 0 && r.driver_missing == 0);
    CHECK(r.raw_counts[TARGET_RAW] == 60 && s.wait_calls == 60 && s.lower_writes == 1 && s.restore_writes == 1);
    for (unsigned i = 1; i <= 60; ++i) CHECK(s.deadlines[i] == s.start_ns + (int64_t)i * SECOND_NS);
}

static void test_each_sample_failure_position(void)
{
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.sample_fail_at = k;
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && s.sample_raw_calls == (unsigned)k);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && r.baseline_confirmed && !r.full_window);
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.sample_override_at = k; s.sample_override_raw = BASELINE_RAW;
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && r.baseline_confirmed && !r.full_window);
        CHECK(s.lower_writes == 1 && s.restore_writes == 0 && s.sample_raw_calls == (unsigned)k);
        CHECK(s.driver_calls == (unsigned)(k - 1));
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.sample_override_at = k; s.sample_override_raw = 0x08;
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && !r.baseline_confirmed && !r.full_window);
        CHECK(s.lower_writes == 1 && s.restore_writes == 0 && s.sample_raw_calls == (unsigned)k);
        CHECK(s.driver_calls == (unsigned)(k - 1));
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.log_fail_at = k;
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)k && !r.full_window && r.baseline_confirmed);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && s.sample_raw_calls == (unsigned)k);
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.cancel_at = 2 + 2 * (k - 1);
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && !r.full_window && r.baseline_confirmed);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && s.sample_raw_calls == (unsigned)(k - 1));
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.wait_fail_at = k;
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && !r.full_window && r.baseline_confirmed);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && s.sample_raw_calls == (unsigned)(k - 1));
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.now_fail_call = 3 + 2 * (k - 1);
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)(k - 1) && !r.full_window && r.baseline_confirmed);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && s.sample_raw_calls == (unsigned)k);
    }
    for (int k = 1; k <= SAMPLE_COUNT; ++k) {
        int rc;
        struct sim s = sim_default(); s.now_fail_call = 4 + 2 * (k - 1);
        struct result r = run_sim(&s, &rc);
        CHECK(r.samples == (unsigned)k && !r.full_window && r.baseline_confirmed);
        CHECK(s.lower_writes == 1 && s.restore_writes == 1 && s.sample_raw_calls == (unsigned)k);
    }
}

static void test_cancellation_and_timing_edges(void)
{
    int rc;
    struct sim s = sim_default(); s.cancel_at = 1;
    struct result r = run_sim(&s, &rc);
    CHECK(!r.lower_attempted && s.writes == 0 && !r.baseline_confirmed);

    s = sim_default(); s.now_fail_call = 1;
    r = run_sim(&s, &rc);
    CHECK(!r.lower_attempted && s.writes == 0);

    s = sim_default(); s.now_fail_call = 2;
    r = run_sim(&s, &rc);
    CHECK(r.lower_attempted && s.lower_writes == 1 && s.restore_writes == 1 && r.baseline_confirmed);

    s = sim_default(); s.late_record = true;
    r = run_sim(&s, &rc);
    CHECK(!r.full_window && r.samples == 1 && r.baseline_confirmed);
    CHECK(s.sample_raw_calls == 1 && s.wait_calls == 1 && s.lower_writes == 1 && s.restore_writes == 1);
}

int main(int argc, char **argv)
{
    if (argc > 2 || (argc == 2 && strcmp(argv[1], "--self-test") != 0)) {
        fprintf(stderr, "usage: %s [--self-test]\n", argv[0]);
        return 2;
    }
    test_transport();
    test_basic_scenarios();
    test_each_sample_failure_position();
    test_cancellation_and_timing_edges();
    char *production_argv[] = {(char *)"observe1115", (char *)"--self-test", NULL};
    CHECK(production_main(2, production_argv) == 0);
    printf("OFFLINE_TESTS_%s: cases=%lu assertions=%lu; no /sys, /dev or hardware mode used.\n",
           failures ? "FAILED" : "PASSED", cases_run, checks);
    return failures ? 1 : 0;
}
