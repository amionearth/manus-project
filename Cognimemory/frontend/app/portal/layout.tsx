import { ChatProvider } from "@/components/chat-provider";
import { FamilyShell } from "@/components/family-shell";

export default function PortalLayout({ children }: { children: React.ReactNode }) {
  return (
    <ChatProvider>
      <FamilyShell>{children}</FamilyShell>
    </ChatProvider>
  );
}
