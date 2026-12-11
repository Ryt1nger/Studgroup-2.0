import { expect, it } from "vitest";
import { bindBrowserViewport } from "./viewport";

it("updates the visible area and removes listeners on disposal", () => {
  const visual = Object.assign(new EventTarget(), { height: 800 });
  const win = Object.assign(new EventTarget(), {
    visualViewport: visual,
    innerHeight: 800,
  });
  const values = new Map<string, string>();
  const root = {
    style: {
      setProperty: (name: string, value: string) => values.set(name, value),
      removeProperty: (name: string) => values.delete(name),
    },
  };
  const dispose = bindBrowserViewport(
    win as unknown as Window,
    root as unknown as HTMLElement,
  );
  expect(values.get("--sg-visible-height")).toBe("800px");
  visual.height = 500;
  visual.dispatchEvent(new Event("resize"));
  expect(values.get("--sg-visible-height")).toBe("500px");
  expect(values.get("--sg-occluded-height")).toBe("300px");
  dispose();
  expect(values.size).toBe(0);
  visual.dispatchEvent(new Event("resize"));
  expect(values.size).toBe(0);
});
