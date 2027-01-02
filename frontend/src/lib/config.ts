import { z } from "zod";

export const ApiMode = {
  Mock: "mock",
  Live: "live",
} as const;
export type ApiMode = (typeof ApiMode)[keyof typeof ApiMode];

const DEFAULT_MOCK_LATENCY_MS = 150;
/** A FastAPI running on the developer's machine. Never used by a live build (it must say). */
const DEV_API_BASE_URL = "http://localhost:8000";

/**
 * OpenStreetMap's own tile servers: fine for development and the mock demo, but their usage
 * policy rules out a production app. A live build must name its own provider.
 */
const DEV_MAP_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const DEV_MAP_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

const IS_PRODUCTION_BUILD = process.env.NODE_ENV === "production";

const configSchema = z
  .object({
    apiMode: z.enum([ApiMode.Mock, ApiMode.Live]),
    /** Required in a live build; development and the mock fall back to a local FastAPI. */
    apiBaseUrl: z.url().optional(),
    mockLatencyMs: z.coerce.number().int().min(0).max(10_000).default(DEFAULT_MOCK_LATENCY_MS),
    /** The developer pages (/ui, /preview). Off unless asked for, and never in live mode. */
    devPages: z.boolean(),
    mapTileUrl: z.url().optional(),
    /**
     * The API's WebSocket (wss://<api host>/api/v1/ws) for live updates. Optional: without it
     * the pages keep checking every minute. It goes straight to the API host, since the
     * site's /api proxy can't carry a WebSocket; a one-minute ticket signs it in.
     */
    wsUrl: z.url().optional(),
    mapAttribution: z.string().optional(),
    /**
     * A shared test deployment with no SMS yet: show the one-time code the server returns on
     * the sign-in page. Never for the real launch: anyone could then sign in as anyone.
     */
    demoLogin: z.boolean(),
  })
  .superRefine((config, ctx) => {
    if (config.apiMode === ApiMode.Live && IS_PRODUCTION_BUILD && !config.apiBaseUrl) {
      ctx.addIssue({
        code: "custom",
        path: ["apiBaseUrl"],
        message: "Set NEXT_PUBLIC_API_BASE_URL to the FastAPI server for a live build.",
      });
    }
    if (config.apiMode === ApiMode.Live && IS_PRODUCTION_BUILD && !config.mapTileUrl) {
      ctx.addIssue({
        code: "custom",
        path: ["mapTileUrl"],
        message: "Set NEXT_PUBLIC_MAP_TILE_URL to the university's tile provider for a live build.",
      });
    }
  })
  .transform((config) => ({
    ...config,
    apiBaseUrl: config.apiBaseUrl ?? DEV_API_BASE_URL,
    devPages: config.devPages && config.apiMode === ApiMode.Mock,
    mapTileUrl: config.mapTileUrl ?? DEV_MAP_TILE_URL,
    mapAttribution: config.mapAttribution ?? DEV_MAP_ATTRIBUTION,
  }));

type AppConfig = z.infer<typeof configSchema>;

/**
 * A production build has to say which server it talks to: a forgotten NEXT_PUBLIC_API_MODE
 * used to fall back to the mock server, with its demo accounts. Development and tests still
 * default to the mock.
 */
function apiModeFromEnv(): string | undefined {
  const value = process.env.NEXT_PUBLIC_API_MODE || undefined;
  if (value === undefined && IS_PRODUCTION_BUILD) {
    throw new Error(
      'NEXT_PUBLIC_API_MODE is not set. Use "live" with NEXT_PUBLIC_API_BASE_URL, or "mock" for the demo (see .env.example).',
    );
  }
  return value ?? ApiMode.Mock;
}

function devPagesFromEnv(): boolean {
  const value = process.env.NEXT_PUBLIC_DEV_PAGES;
  if (value === undefined || value === "") return !IS_PRODUCTION_BUILD;
  return value === "true";
}

/**
 * Public runtime configuration, validated once at start-up. Each variable is read by its full
 * name so Next.js can inline it into the browser bundle. See .env.example.
 */
export const appConfig: AppConfig = configSchema.parse({
  apiMode: apiModeFromEnv(),
  apiBaseUrl: process.env.NEXT_PUBLIC_API_BASE_URL || undefined,
  mockLatencyMs: process.env.NEXT_PUBLIC_MOCK_LATENCY_MS || undefined,
  devPages: devPagesFromEnv(),
  mapTileUrl: process.env.NEXT_PUBLIC_MAP_TILE_URL || undefined,
  wsUrl: process.env.NEXT_PUBLIC_WS_URL || undefined,
  mapAttribution: process.env.NEXT_PUBLIC_MAP_ATTRIBUTION || undefined,
  demoLogin: process.env.NEXT_PUBLIC_DEMO_LOGIN === "true",
});

export const isMockMode = appConfig.apiMode === ApiMode.Mock;
export const areDevPagesOn = appConfig.devPages;
/** The sign-in page shows the server's demo code: always in the mock, in live mode only when asked. */
export const showsDemoCode = isMockMode || appConfig.demoLogin;
