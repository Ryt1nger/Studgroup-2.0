import type { PreparationTasks } from "./CompletionView";

// Equal milestone weights, not elapsed time. Only server readiness unlocks 100.
export function preparationPercent(tasks: PreparationTasks, ready: boolean) {
  if (ready) return 100;
  let points = 0;
  for (const status of tasks) {
    if (status === "done" || status === "reused") points += 25;
    if (status === "running") points += 5;
  }
  return Math.min(95, points);
}
