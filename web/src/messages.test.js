import { describe, expect, it } from "vitest";
import { messages, translate } from "./messages.js";

describe("messages", () => {
  it("has the same keys in every language", () => {
    const bg = Object.keys(messages.bg).sort();
    const en = Object.keys(messages.en).sort();
    expect(bg).toEqual(en);
  });

  it("has no empty text", () => {
    for (const lang of Object.keys(messages)) {
      for (const [key, text] of Object.entries(messages[lang])) {
        expect(text.trim(), `${lang}.${key}`).not.toBe("");
      }
    }
  });

  it("uses the same {placeholders} in both languages", () => {
    const names = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
    for (const key of Object.keys(messages.en)) {
      expect(names(messages.bg[key]), key).toEqual(names(messages.en[key]));
    }
  });

  it("fills placeholders and falls back to English, then to the key", () => {
    expect(translate("en", "services.minutes", { n: 30 })).toBe("30 min");
    expect(translate("bg", "services.minutes", { n: 30 })).toBe("30 мин");
    expect(translate("de", "nav.logout")).toBe("Log out");
    expect(translate("en", "no.such.key")).toBe("no.such.key");
  });
});
