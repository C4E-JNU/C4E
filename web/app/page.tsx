"use client";

import { useState } from "react";
import Landing from "@/components/Landing";
import Workspace from "@/components/Workspace";

export default function Page() {
  const [view, setView] = useState<"landing" | "workspace">("landing");
  if (view === "landing") return <Landing onEnter={() => setView("workspace")} />;
  return <Workspace onBack={() => setView("landing")} />;
}
