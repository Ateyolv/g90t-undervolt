# VMDDR 500 mV / 3 s helper usage

## Scope

This is a one-shot userspace experiment helper, not a Magisk module or boot-time service. Fixed target: MT6360 PMIC bus 5, address `0x1a`, VMDDR/LDO6 VSEL `0x3b`. Starting selector must be CRC-verified raw `0x25` (nominal 750 mV) twice. The only lower selector is raw `0x00` (nominal 500 mV); the only restore selector is raw `0x25`.

**500 mV is the lowest selector in the reference driver's declared range, not a proven safe DDRPHY voltage. A hang may occur before the three-second wait finishes; the same userspace process cannot restore while the system is stalled. Data loss/corruption and failure to complete restoration are possible.**

## Run on device

Place the AArch64 binary and launcher in `/sdcard/Download/DSH-Go`. In the existing Android root terminal:

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vmddr-hold500-3s-r1.sh" --run
```

The launcher verifies the fixed binary SHA-256, copies it to an executable private temporary directory and runs the software self-test before the hardware mode. The experiment then checks driver bindings, PMIC identity, regulator name/constraints, I2C node identity, and two initial CRC-valid raw reads.

If lowering and target readback succeed, it schedules three one-second observations. Any read/log/timing error stops observation; it will not catch up missed samples. When the process remains alive through the window, it reads the raw selector once more and writes `0x25` only if that guard read is `0x00`. It performs one final raw readback after a restore attempt. Unknown selector values are never overwritten.

This is not an independent hardware timer. The adapter/kernel may retry internal transfers; the helper does not alter those settings. Restore guard read and restore write are separate transfers, not atomic against kernel/firmware changes. A shared process lock coordinates only with the companion VDRAM2 r2 helper, not firmware or other writers.

## Restore-only mode

If Android remains available after an interrupted run, first inspect the status and current VMDDR raw selector. The fixed restore-only entry accepts only raw `0x00` or baseline `0x25`; it writes `0x25` only after two matching initial reads of `0x00`:

```sh
s=/sdcard/Download/DSH-Go
sh "$s/mt6360-vmddr-hold500-3s-r1.sh" --restore-only
```

It never lowers voltage. If the run reports `BASELINE_NOT_CONFIRMED_DO_NOT_RERUN`, do not rerun the experiment; preserve the output and inspect the device state first.

## Result interpretation

- `COMPLETED_BASELINE_750_RAW_CONFIRMED`: all three scheduled samples and final baseline selector were observed; this still does not establish analog voltage or DDR stability.
- `STOPPED_BASELINE_750_RAW_CONFIRMED`: stopped early or with an error but observed baseline afterward.
- `BASELINE_NOT_CONFIRMED_DO_NOT_RERUN`: at least one value-write was attempted and baseline was not verified; do not repeat the lowering run.
- No final report after a phone lockup: result details are unknown. A freeze is consistent with instability but alone does not prove raw `0x00`, exact 500 mV output, a complete 3-second hold, or restore status. See [DEVICE_RESULT.md](DEVICE_RESULT.md).

All voltage labels are selector-decoded nominal settings, not physical measurements. See [build and test record](../verification/BUILD_VALIDATION.txt).
