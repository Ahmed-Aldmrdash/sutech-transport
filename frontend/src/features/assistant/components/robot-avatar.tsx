import { cn } from "@/lib/cn";

/**
 * The assistant's face: a friendly robot head drawn as vector art, so it stays sharp at any
 * size and screen density. Brand colors: white shell, teal visor, coral antenna tip.
 */
export function RobotAvatar({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 64 64"
      aria-hidden="true"
      focusable="false"
      className={cn("shrink-0", className)}
    >
      <defs>
        <linearGradient id="sut-robot-shell" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#FFFFFF" />
          <stop offset="1" stopColor="#E6DDEB" />
        </linearGradient>
        <linearGradient id="sut-robot-visor" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#2E8C9C" />
          <stop offset="1" stopColor="#1C5E6A" />
        </linearGradient>
      </defs>
      {/* antenna */}
      <rect x="30.5" y="6" width="3" height="9" rx="1.5" fill="#E6DDEB" />
      <circle cx="32" cy="6.5" r="4" fill="#CF644B" />
      <circle cx="30.8" cy="5.3" r="1.2" fill="#FFFFFF" opacity="0.7" />
      {/* ears */}
      <rect x="5" y="28" width="6" height="14" rx="3" fill="#E6DDEB" />
      <rect x="53" y="28" width="6" height="14" rx="3" fill="#E6DDEB" />
      {/* head */}
      <rect x="9" y="14" width="46" height="40" rx="14" fill="url(#sut-robot-shell)" />
      {/* visor */}
      <rect x="14" y="22" width="36" height="20" rx="10" fill="url(#sut-robot-visor)" />
      <rect x="17" y="24" width="14" height="3" rx="1.5" fill="#FFFFFF" opacity="0.25" />
      {/* eyes */}
      <ellipse cx="24.5" cy="32" rx="3.6" ry="4.2" fill="#FFFFFF" />
      <ellipse cx="39.5" cy="32" rx="3.6" ry="4.2" fill="#FFFFFF" />
      <circle cx="25.5" cy="30.6" r="1.3" fill="#1C5E6A" />
      <circle cx="40.5" cy="30.6" r="1.3" fill="#1C5E6A" />
      {/* smile */}
      <path
        d="M25 46.5 Q32 51 39 46.5"
        fill="none"
        stroke="#58286E"
        strokeWidth="2.6"
        strokeLinecap="round"
      />
    </svg>
  );
}
