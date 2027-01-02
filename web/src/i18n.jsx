import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { LANGUAGES, translate } from "./messages.js";

const LANG_KEY = "zapishi.lang";
const I18nContext = createContext(null);

function initialLanguage() {
  try {
    const saved = localStorage.getItem(LANG_KEY);
    if (LANGUAGES.includes(saved)) return saved;
  } catch {
    /* no storage */
  }
  return navigator.language?.toLowerCase().startsWith("bg") ? "bg" : "en";
}

export function I18nProvider({ children }) {
  const [lang, setLangState] = useState(initialLanguage);

  const setLang = useCallback((next) => {
    setLangState(next);
    document.documentElement.lang = next;
    try {
      localStorage.setItem(LANG_KEY, next);
    } catch {
      /* no storage */
    }
  }, []);

  const value = useMemo(
    () => ({ lang, setLang, t: (key, params) => translate(lang, key, params) }),
    [lang, setLang],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n() {
  return useContext(I18nContext);
}
