export function bindBrowserViewport(
  win: Window,
  root: HTMLElement,
): () => void {
  const visual = win.visualViewport;
  const sync = () => {
    const height = visual?.height ?? win.innerHeight;
    root.style.setProperty("--sg-visible-height", height + "px");
    // Difference is a layout hint, not a reliable keyboard-open flag.
    root.style.setProperty(
      "--sg-occluded-height",
      Math.max(0, win.innerHeight - height) + "px",
    );
  };
  sync();
  win.addEventListener("resize", sync);
  visual?.addEventListener("resize", sync);
  visual?.addEventListener("scroll", sync);
  return () => {
    win.removeEventListener("resize", sync);
    visual?.removeEventListener("resize", sync);
    visual?.removeEventListener("scroll", sync);
    root.style.removeProperty("--sg-visible-height");
    root.style.removeProperty("--sg-occluded-height");
  };
}
