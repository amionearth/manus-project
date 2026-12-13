"use client";

import { useState } from "react";
import { InviteAccept } from "@/components/invite-accept";

export default function JoinPage() {
  const [token] = useState(() => {
    if (typeof window === "undefined") return "";
    return new URLSearchParams(window.location.search).get("invite")?.trim() ?? "";
  });
  return <InviteAccept token={token} />;
}
