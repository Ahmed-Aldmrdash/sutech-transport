import { describe, expect, it } from "vitest";
import { appConfig } from "@/lib/config";
import { fileUrl } from "./file-url";

describe("fileUrl", () => {
  it("keeps a full link as sent", () => {
    expect(fileUrl().parse("https://files.example/r/1.png?sig=a")).toBe(
      "https://files.example/r/1.png?sig=a",
    );
  });

  it("turns a path on the API into a full link", () => {
    expect(fileUrl().parse("/api/v1/files/demo/receipt.png")).toBe(
      new URL("/api/v1/files/demo/receipt.png", appConfig.apiBaseUrl).toString(),
    );
  });

  it("refuses anything else", () => {
    expect(fileUrl().safeParse("javascript:alert(1)").success).toBe(false);
    expect(fileUrl().safeParse("//evil.example/x.png").success).toBe(false);
    expect(fileUrl().safeParse("receipt.png").success).toBe(false);
  });
});
