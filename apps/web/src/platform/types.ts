// No Telegram SDK types leave the platform layer.
export interface Platform {
  readonly kind: "browser" | "telegram";
  readonly ready: Promise<"ready" | "degraded">;
  getLaunchProof(): string | undefined;
  openTelegramLink?(url: string): void;
  hapticFeedback?(): void;
  dispose(): void;
}
