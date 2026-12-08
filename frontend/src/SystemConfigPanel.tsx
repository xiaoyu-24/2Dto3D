import { ConcurrencySettings } from './ConcurrencySettings';
import { SeriesRulesCard } from './LibraryPanel';

export function SystemConfigPanel() {
  return (
    <div className="system-config-layout" data-testid="system-config-page">
      <ConcurrencySettings />
      <SeriesRulesCard />
    </div>
  );
}
