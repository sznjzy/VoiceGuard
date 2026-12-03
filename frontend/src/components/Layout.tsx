import type { ReactNode } from "react";

export type NavSection = "overview" | "violations" | "calls" | "health";

interface LayoutProps {
  activeSection: NavSection;
  onNavigate: (section: NavSection) => void;
  title: string;
  onRefresh?: () => void;
  children: ReactNode;
}

const NAV_ITEMS: { id: NavSection; label: string }[] = [
  { id: "overview", label: "Operations Overview" },
  { id: "violations", label: "Violation Intelligence" },
  { id: "calls", label: "Call Investigation" },
  { id: "health", label: "System Health" },
];

export function Layout({
  activeSection,
  onNavigate,
  title,
  onRefresh,
  children,
}: LayoutProps) {
  return (
    <div className="app-shell">
      <aside className="sidebar" aria-label="Primary Navigation">
        <div className="brand">
          <div className="brand-title">
            <span className="brand-dot" />
            <span>VoiceGuard</span>
          </div>
          <div className="brand-sub">Safety &amp; Invariant Ops</div>
        </div>
        <nav className="nav-list">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`nav-btn ${activeSection === item.id ? "active" : ""}`}
              onClick={() => onNavigate(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>
      </aside>
      <div className="main-area">
        <header className="topbar">
          <h1 className="topbar-title" style={{ margin: 0 }}>
            {title}
          </h1>
          {onRefresh && (
            <button type="button" className="btn" onClick={onRefresh}>
              Refresh
            </button>
          )}
        </header>
        <main className="content">{children}</main>
      </div>
    </div>
  );
}
