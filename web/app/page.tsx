"use client";

import { useEffect, useState } from "react";
import Landing from "@/components/Landing";
import Workspace from "@/components/Workspace";

export default function Page() {
  const [view, setView] = useState<"landing" | "workspace">("landing");
  const [sessionId, setSessionId] = useState("");

  useEffect(() => {
    setSessionId(crypto.randomUUID());
  }, []);

  if (view === "landing") {
    return <Landing onEnter={() => setView("workspace")} />;
  }

  return (
    <Workspace
      key={sessionId}
      sessionId={sessionId}
      onSessionChange={setSessionId}
      onBack={() => setView("landing")}
    />
  );
}
