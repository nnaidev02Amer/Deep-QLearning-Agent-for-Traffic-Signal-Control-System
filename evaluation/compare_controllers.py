import csv
from pathlib import Path

from tlcs.agent import Agent
from tlcs.constants import TRAINING_SETTINGS_FILE
from tlcs.env import Environment
from tlcs.episode import run_episode
from tlcs.settings import load_testing_settings, load_training_settings


class FixedTimeAgent:
    """Cycles through the four traffic signal phases in order."""

    def __init__(self):
        self.next_action = 0

    def choose_action(self, state):
        action = self.next_action
        self.next_action = (self.next_action + 1) % 4
        return action


def run_controller(name, agent, settings):
    env = Environment(
        n_cars_generated=settings.n_cars_generated,
        max_steps=settings.max_steps,
        yellow_duration=settings.yellow_duration,
        green_duration=settings.green_duration,
        turn_chance=settings.turn_chance,
        gui=settings.gui,
        sumocfg_file=settings.sumocfg_file,
    )

    _, env_stats = run_episode(
        env=env,
        agent=agent,
        seed=settings.episode_seed,
    )

    queues = [stat.queue_length for stat in env_stats]

    return {
        "controller": name,
        "simulation_steps": len(queues),
        "average_queue": round(sum(queues) / len(queues), 2) if queues else 0,
        "maximum_queue": max(queues, default=0),
        "total_queue_vehicle_steps": sum(queues),
    }


def main():
    settings_file = Path("evaluation/final_check.yaml")
    model_path = Path("models/medium_training")

    settings = load_testing_settings(settings_file)

    training_settings = load_training_settings(
        model_path / TRAINING_SETTINGS_FILE
    )

    print("\nRunning trained AI controller...")

    ai_agent = Agent(
        settings=training_settings,
        epsilon=0,
        model_path=model_path,
    )

    ai_results = run_controller("AI Controller", ai_agent, settings)

    print("\nRunning fixed-time controller...")

    fixed_agent = FixedTimeAgent()
    fixed_results = run_controller("Fixed-Time Controller", fixed_agent, settings)

    results = [ai_results, fixed_results]

    output_dir = model_path / "controller_comparison"
    output_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / "comparison_results.csv"

    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)

    print("\n========== COMPARISON RESULTS ==========")

    for result in results:
        print(f"\n{result['controller']}")
        print(f"Average queue: {result['average_queue']} vehicles")
        print(f"Maximum queue: {result['maximum_queue']} vehicles")
        print(f"Total queue-vehicle steps: {result['total_queue_vehicle_steps']}")
        print(f"Simulation steps: {result['simulation_steps']}")

    print(f"\nResults saved to: {csv_path}")


if __name__ == "__main__":
    main()
