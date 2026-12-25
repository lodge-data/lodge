# Hive box workcell

This simulation tests whether individually limited machines can compose the
capabilities required to assemble a pre-cut six-panel box. It intentionally
starts at assembly: no cutter, glue dispenser, rover, or general-purpose arm is
required.

The fleet has six independently named devices:

- carousel: presents a panel;
- overhead camera: estimates pose and verifies geometry;
- XYZ gantry: translates the tool;
- rotating/pressing toolhead: orients and seats a panel;
- two-axis cradle: orients the growing assembly;
- load cell: verifies a press.

Run with the dedicated Isaac Sim 6.0.1 environment:

```bash
${ISAAC_PYTHON:-$HOME/.local/share/isaacsim-6.0.1/bin/python} \
  integrations/isaac_sim/simulations/hive_box_workcell.py \
  --evidence-jsonl /tmp/hive-box-evidence.jsonl
```

Use `--headless` for a smoke run. `--frames-per-motion 1 --hold-frames 1`
keeps CI-like checks short.

## Honest boundary

The first version validates capability coverage, scene dimensions, gross reach,
sequencing, and collision-visible motion. Its force-verification events are
synthetic completion evidence. They do not predict whether a physical wood tab
will seat. A calibrated contact/load-cell model must replace that synthetic
event before simulation results can justify hardware joint design.

The JSONL file stores the complete operation history. It is evidence for the
simulated run, not a preview and not a substitute for rendered camera frames.


## Machining cell digital twin

`machining_cell/` is a live twin of a CNC machining cell driven by a discrete-event factory model that
emits plant-shaped telemetry and MES events. See `machining_cell/README.md`.
