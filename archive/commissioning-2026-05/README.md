# Archived commissioning config (May 2026) — DO NOT RUN

Quarantined 2026-12-08 (debug campaign item A6b). Kept for history only.

`industry-cam-commissioning.ini` predates the 2026-05-20 axis-convention
"triple flip". It loads the **live** `industry-cam.hal` but carries the old
signs: Z `STEP_SCALE = +27093.333` with `ENCODER_SCALE = +5080`. Against the
live HAL that is positive feedback on Z — a runaway until following error
trips. X has both signs flipped (stable but moving backwards). It also has no
`[EMCIO]`/G7 startup and the old Z limits.

The files are renamed `*.DO-NOT-RUN` so the LinuxCNC config picker and tab
completion never offer them. The only machine config is `industry-cam.ini`
(see CLAUDE.md, "Never flip ENCODER_SCALE alone").
