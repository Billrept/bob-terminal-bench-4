#!/usr/bin/env python3
"""Recompute cumulative pass rates from per-task Terminal-Bench verifier counts."""

import argparse
import csv
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path, nargs='?', default=(
        Path(__file__).resolve().parents[1] / 'results' / 'tb40.csv'
    ))
    args = parser.parse_args()

    with args.results.open(newline='') as file:
        rows = list(csv.DictReader(file))
    if len(rows) != 66 or len({row['task'] for row in rows}) != 66:
        parser.error('expected 66 distinct tasks')

    task_counts = {'cpu': [0, 0, 0], 'gpu': [0, 0, 0]}
    for row in rows:
        try:
            counts = task_counts[row['hardware']]
            scored = int(row['scored_attempts'])
            passed = int(row['passing_attempts'])
        except (KeyError, ValueError):
            parser.error(f"invalid counts for {row['task']!r}")
        if not 0 <= passed <= scored:
            parser.error(f"invalid verifier counts for {row['task']!r}")
        counts[0] += 1
        counts[1] += scored > 0
        counts[2] += passed > 0

    non_gpu_total, non_gpu_scored, non_gpu_passed = task_counts['cpu']
    gpu_total, gpu_scored, gpu_passed = task_counts['gpu']
    if (non_gpu_total, gpu_total) != (63, 3):
        parser.error('expected 63 non-GPU tasks and 3 GPU tasks')
    full_passed = non_gpu_passed + gpu_passed
    print(f'Full denominator: {full_passed}/66 ({full_passed / 66:.2%})')
    print(f'Non-GPU subset: {non_gpu_passed}/63 ({non_gpu_passed / 63:.2%})')
    print(f'Verifier coverage: {non_gpu_scored + gpu_scored}/66 tasks')
    print(f'GPU coverage: {gpu_scored}/3 tasks scored, {gpu_passed}/3 passed')


if __name__ == '__main__':
    main()
