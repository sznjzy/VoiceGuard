import { useState } from "react";
import { Layout, type NavSection } from "./components/Layout";
import { CallDetailPage } from "./pages/CallDetailPage";
import { CallsPage } from "./pages/CallsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { SystemHealthPage } from "./pages/SystemHealthPage";
import { ViolationsPage } from "./pages/ViolationsPage";

const SECTION_TITLES: Record<NavSection, string> = {
  overview: "Operations Overview",
  violations: "Violation Intelligence",
  calls: "Call Investigation",
  health: "System Health",
};

export function App() {
  const [section, setSection] = useState<NavSection>("overview");
  const [selectedCallId, setSelectedCallId] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  function handleNavigate(next: NavSection) {
    setSection(next);
    setSelectedCallId(null);
  }

  function handleSelectCall(callId: string) {
    setSection("calls");
    setSelectedCallId(callId);
  }

  return (
    <Layout
      activeSection={section}
      onNavigate={handleNavigate}
      title={selectedCallId ? "Call Investigation Workbench" : SECTION_TITLES[section]}
      onRefresh={() => setRefreshTick((t) => t + 1)}
    >
      {section === "overview" && <OverviewPage refreshTick={refreshTick} />}
      {section === "violations" && (
        <ViolationsPage refreshTick={refreshTick} onSelectCall={handleSelectCall} />
      )}
      {section === "calls" && !selectedCallId && (
        <CallsPage refreshTick={refreshTick} onSelectCall={handleSelectCall} />
      )}
      {section === "calls" && selectedCallId && (
        <CallDetailPage
          callId={selectedCallId}
          refreshTick={refreshTick}
          onBack={() => setSelectedCallId(null)}
        />
      )}
      {section === "health" && <SystemHealthPage refreshTick={refreshTick} />}
    </Layout>
  );
}

export default App;
