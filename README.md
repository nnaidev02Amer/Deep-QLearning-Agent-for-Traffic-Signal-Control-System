# Deep Q-Learning Agent for Traffic Signal Control

A PyTorch Deep Q-Learning (DQN) agent that learns to control a single 4-way signalised intersection simulated in
**SUMO**, plus a live web dashboard that runs the trained agent on the real SUMO simulation and streams vehicles,
signal state and KPIs to the browser.

> Based on [AndreaVidali/Deep-QLearning-Agent-for-Traffic-Signal-Control](https://github.com/AndreaVidali/Deep-QLearning-Agent-for-Traffic-Signal-Control)
> (MIT). See [Attribution](#license-and-attribution).

## Features

- **DQN agent**: epsilon-greedy policy, experience replay, configurable fully connected network (`src/tlcs`).
- **SUMO environment** driven through TraCI: state = 80 binary cells from discretised incoming lanes, 4 signal actions.
- **CLI** (`tlcs train` / `tlcs test`) that writes the trained model, a copy of the settings and reward / delay /
  queue plots.
- **Live dashboard** (Flask backend + single-page frontend, Server-Sent Events): start / pause / resume / stop / reset,
  simulation speed, controller, model, seed and episode size. A *fixed-cycle* controller is available as a comparison
  baseline only.
- **Evaluation script** comparing the trained agent with a fixed-time controller (`evaluation/compare_controllers.py`).
- **Cosmetic SUMO visuals** (`simulation/build_visuals.py`) that do not alter the road network, lane ids or phases.
- Pre-trained models included in `models/` (`medium_training`, `quick_test`).

## Technology stack

Python 3.13 · PyTorch · SUMO + TraCI · Flask · Typer · Pydantic · NumPy · Matplotlib · PyYAML ·
[uv](https://docs.astral.sh/uv/) for dependency management · plain HTML/CSS/JS frontend.

## Project structure

```
.
├── backend/                 Flask API + SSE stream for the dashboard
│   └── server.py
├── frontend/                Dashboard (single-page app served by the backend)
│   └── index.html
├── simulation/              SUMO assets
│   ├── environment.net.xml  road network (do not edit: lane ids/phases define the DQN state)
│   ├── sumo_config.sumocfg  SUMO configuration
│   ├── visuals.add.xml, viewsettings.xml   cosmetic decor (generated)
│   └── build_visuals.py     regenerates the cosmetic files
├── src/tlcs/                Core Python package (installed as `tlcs`)
│   ├── agent.py, model.py, memory.py   DQN agent, network, replay buffer
│   ├── env.py, generator.py, episode.py SUMO/TraCI environment, route generation
│   ├── main.py, cli.py, plots.py        training / testing orchestration, CLI, plots
│   └── constants.py, settings.py, visuals.py, logger.py
├── training/                Training configs (training_settings.yaml, medium_training.yaml, quick_test.yaml)
├── evaluation/              Test configs + compare_controllers.py
├── models/                  Trained models and their plots / test outputs (tracked in Git)
├── tests/                   Smoke tests
├── docs/                    Documentation and images
├── pyproject.toml, uv.lock  Project metadata and locked dependencies
└── LICENSE
```

All commands below are run **from the project root**; configuration paths (e.g. `simulation/sumo_config.sumocfg`) are
relative to it.

## Prerequisites

| Requirement | Notes |
|---|---|
| Windows 10/11 + PowerShell | |
| [uv](https://docs.astral.sh/uv/) | Installs Python 3.13 and the dependencies |
| Python 3.13 | `pyproject.toml` requires `>=3.13,<3.14`; uv can download it |
| [SUMO](https://sumo.dlr.de/docs/Installing/) | `sumo` / `sumo-gui` available and `SUMO_HOME` set |
| GPU | Optional - training runs on CPU by default |

## Installation (Windows PowerShell)

```powershell
git clone https://github.com/nnaidev02Amer/Deep-QLearning-Agent-for-Traffic-Signal-Control-System.git
cd Deep-QLearning-Agent-for-Traffic-Signal-Control-System

uv sync                         # creates .venv and installs everything
.\.venv\Scripts\Activate.ps1    # activate the environment
tlcs --help                     # verify the CLI is installed
```

If script execution is blocked, run once: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
Without activating, prefix commands with `uv run` (for example `uv run tlcs --help`).

## SUMO setup and environment configuration

1. Install SUMO from <https://sumo.dlr.de/docs/Installing/>.
2. Set `SUMO_HOME` to the SUMO install folder and make sure its `bin` folder is on `PATH`.

   ```powershell
   # current session only (adjust the path to your installation)
   $env:SUMO_HOME = "C:\Program Files (x86)\SUMO"
   $env:Path += ";$env:SUMO_HOME\bin"

   # persist for future sessions
   [Environment]::SetEnvironmentVariable("SUMO_HOME", "C:\Program Files (x86)\SUMO", "User")
   ```

3. Verify:

   ```powershell
   echo $env:SUMO_HOME
   sumo --version
   ```

Restart PowerShell after changing user-level environment variables.

## Run the dashboard

```powershell
python -m backend.server
```

Then open <http://127.0.0.1:5000>.

Usage:

- The page loads with the default trained model `medium_training`; pick another model, controller (*AI* or the
  *fixed-cycle* baseline), seed, episode length, traffic volume and speed.
- **Start** runs the model on the real SUMO simulation; **Pause / Resume / Stop / Reset** control the run.
- Vehicles, signal phase and KPIs (queue length, waiting time, reward, speed) stream live; finished runs are listed in
  the *runs* table.
- Optional: enable the native SUMO-GUI window from the controls.

Backend API (used by the dashboard): `/api/health`, `/api/models`, `/api/status`, `/api/network`, `/api/start`,
`/api/stop`, `/api/pause`, `/api/resume`, `/api/speed`, `/api/reset`, `/api/history`, `/api/runs`,
`/api/training/<model>`, `/api/stream`.

## Training and evaluation

Settings are YAML files validated at runtime. Defaults: `training/training_settings.yaml` and
`evaluation/testing_settings.yaml`. Both commands ask before overwriting an existing folder.

```powershell
# Train (default: training/training_settings.yaml -> writes to models/)
tlcs train --out-path models/run-01

# Train with another config
tlcs train --settings-file training/quick_test.yaml --out-path models/my_quick_run

# Test a trained model (results go to models/<run>/<test-name>/)
tlcs test --model-path models/run-01 --test-name my_test

# Headless, shorter test using a ready-made config
tlcs test --settings-file evaluation/final_check.yaml --model-path models/medium_training --test-name check

# Compare the trained agent with a fixed-time controller
# (reads evaluation/final_check.yaml, uses models/medium_training,
#  writes models/medium_training/controller_comparison/comparison_results.csv)
python evaluation/compare_controllers.py
```

Note: the default `evaluation/testing_settings.yaml` sets `gui: true` and 5400 steps, so `tlcs test` without
`--settings-file` opens the SUMO-GUI and takes a while. Use `gui: false` for headless runs.

Each training run writes `trained_model.pt`, `training_settings.yaml`, `plot_reward.png`, `plot_delay.png`,
`plot_queue.png` and matching `*_data.txt` files. Test runs write reward/queue plots and data in a subfolder.
The dashboard lists a folder in `models/` as a model when it contains both `trained_model.pt` and
`training_settings.yaml`.

### Key settings

`training_settings.yaml`: `gui`, `total_episodes`, `max_steps`, `n_cars_generated`, `green_duration`,
`yellow_duration`, `turn_chance`, `num_layers`, `width_layers`, `batch_size`, `learning_rate`, `training_epochs`,
`memory_size_min`, `memory_size_max`, `gamma`, `sumocfg_file`.
`testing_settings.yaml` mirrors the simulation settings and adds `episode_seed` for reproducible test episodes.

## Methodology (short)

- **State**: 8 lane groups x 10 distance buckets = 80 binary cells (1 if a vehicle occupies the cell).
- **Actions**: 4 green phases (NS straight/right, NS left, EW straight/right, EW left); yellow inserted automatically.
- **Reward**: decrease in cumulative waiting time, `previous_total_wait - current_total_wait`.
- **Learning**: epsilon decays linearly from 1.0 to 0 over training, Q-targets `r + gamma * max Q(s', a')`,
  experience replay, MSE loss, Adam optimiser.
- **Traffic**: routes generated per episode from a Weibull departure distribution; seeds make runs reproducible.

<p align="center"><img src="docs/images/env.png" width="420" alt="Intersection layout"/></p>
<p align="center"><img src="docs/images/fig_state_model.png" width="520" alt="State representation"/></p>

## Tests

```powershell
python -m unittest discover -s tests -v
```

The smoke tests check the folder layout, config paths, settings validation, loading of the trained model and the
backend endpoints (they do not start a SUMO simulation).

## Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError: No module named 'backend'` / `'tlcs'` | Run from the project root with the virtual environment activated (`.\.venv\Scripts\Activate.ps1`) after `uv sync`. |
| `'tlcs' is not recognized` | Activate the environment or use `uv run tlcs ...`. |
| `sumo` not recognised / `SUMO_HOME` not set / `traci` cannot start SUMO | Install SUMO, set `SUMO_HOME`, add `%SUMO_HOME%\bin` to `PATH`, restart PowerShell. |
| `SUMO config not found at ...` | You are not in the project root, or `sumocfg_file` in the YAML is wrong (should be `simulation/sumo_config.sumocfg`). |
| Port 5000 already in use / dashboard shows old behaviour | Another server is still running. Find it with `netstat -ano \| findstr :5000`, stop it (`Stop-Process -Id <PID>`), start the server again. |
| `no trained model found in models/` | Train one with `tlcs train --out-path models/<name>`, or restore `models/`. |
| `tlcs test` opens SUMO-GUI for a long time | The default test config uses `gui: true`; pass `--settings-file evaluation/final_check.yaml` for a short headless test. |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
| Python version error during `uv sync` | The project needs Python 3.13; `uv python install 3.13`. |

## License and attribution

Released under the MIT License - see [LICENSE](LICENSE).

This project is derived from
[Deep-QLearning-Agent-for-Traffic-Signal-Control](https://github.com/AndreaVidali/Deep-QLearning-Agent-for-Traffic-Signal-Control)
by Andrea Vidali (MIT). The dashboard, backend API, vehicle-mix / SUMO visual additions, evaluation script and the folder
reorganisation are local additions on top of that work.
