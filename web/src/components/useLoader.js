import { useCallback, useEffect, useState } from "react";
import { ApiError, errorKey } from "../api.js";

// Loads a list when the screen opens. A 401 means the token expired: tell the dashboard.
export function useLoader(loader, onSessionExpired) {
  const [state, setState] = useState({ status: "loading", data: [], errorKey: "" });

  const reload = useCallback(() => {
    let cancelled = false;
    setState((s) => ({ ...s, status: "loading" }));
    loader().then(
      (data) => !cancelled && setState({ status: "ready", data, errorKey: "" }),
      (error) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 401) onSessionExpired();
        else setState({ status: "error", data: [], errorKey: errorKey(error) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [loader, onSessionExpired]);

  useEffect(() => reload(), [reload]);
  return { ...state, reload };
}
