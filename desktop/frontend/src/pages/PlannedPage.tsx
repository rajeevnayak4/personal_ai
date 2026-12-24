import { CircleCheck } from "lucide-react";
import type { ReactNode } from "react";
import { Card, PageHeader } from "../components/ui";
import type { NavItem } from "../navigation";

/**
 * Shown for sections that are not built yet. It states honestly which phase
 * delivers the section and what it will do, with no non-functional controls.
 */
export function PlannedPage({ item, children }: { item: NavItem; children?: ReactNode }) {
  const Icon = item.icon;
  return (
    <div className="page" data-page={item.path.slice(1)}>
      <PageHeader title={item.label} subtitle={item.description} />
      <Card>
        <div className="planned">
          <div className="planned-icon"><Icon size={28} aria-hidden /></div>
          <div>
            <p className="planned-phase">Arrives in Phase {item.phase}</p>
            <p className="muted">This section is not built yet. When it is, it will provide:</p>
            <ul className="planned-list">
              {item.planned.map((p) => (
                <li key={p}><CircleCheck size={15} aria-hidden /> {p}</li>
              ))}
            </ul>
          </div>
        </div>
      </Card>
      {children}
    </div>
  );
}
