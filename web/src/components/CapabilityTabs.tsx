const TABS = [
  { id: "experts", label: "专家" },
  { id: "skills", label: "技能" },
  { id: "connectors", label: "连接器" },
] as const;

export type CapabilityTab = (typeof TABS)[number]["id"];

export default function CapabilityTabs({ active }: { active: CapabilityTab }) {
  return (
    <nav className="capability-tabs" aria-label="能力中心">
      {TABS.map((tab) => (
        <a
          key={tab.id}
          href={`#/${tab.id}`}
          aria-current={active === tab.id ? "page" : undefined}
          className={active === tab.id ? "active" : ""}
        >
          {tab.label}
        </a>
      ))}
    </nav>
  );
}
