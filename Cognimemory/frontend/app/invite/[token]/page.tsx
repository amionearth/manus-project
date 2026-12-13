"use client";

import { useParams } from "next/navigation";
import { InviteAccept } from "@/components/invite-accept";

export default function InviteTokenPage() {
  const params = useParams<{ token: string }>();
  return <InviteAccept token={String(params.token ?? "")} />;
}
