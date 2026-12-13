"use client";

import { createContext, useContext, useEffect, useMemo, useState } from "react";

type ModeState = {
  expert: boolean;
  setExpert: (on: boolean) => void;
  ready: boolean;
};

const ModeContext = createContext<ModeState>({ expert: false, setExpert: () => {}, ready: false });
const KEY = "cm_expert_mode";

export function ModeProvider({ children }: { children: React.ReactNode }) {
  const [expert, setExpertState] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    try {
      setExpertState(window.localStorage.getItem(KEY) === "1");
    } catch {
      /* first run */
    }
    setReady(true);
  }, []);

  const setExpert = (on: boolean) => {
    setExpertState(on);
    try {
      window.localStorage.setItem(KEY, on ? "1" : "0");
    } catch {
      /* private mode */
    }
  };

  const value = useMemo(() => ({ expert, setExpert, ready }), [expert, ready]);
  return <ModeContext.Provider value={value}>{children}</ModeContext.Provider>;
}

export function useMode(): ModeState {
  return useContext(ModeContext);
}
