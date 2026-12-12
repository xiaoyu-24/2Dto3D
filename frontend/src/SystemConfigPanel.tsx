import { ConcurrencySettings } from './ConcurrencySettings';
import { ExternalResearchSettingsCard } from './ExternalResearchSettings';
import { SeriesRulesCard } from './LibraryPanel';

export function SystemConfigPanel() {
  return (
    <div className="system-config-layout" data-testid="system-config-page">
      <ConcurrencySettings />
      <ExternalResearchSettingsCard />
      <SeriesRulesCard />
    </div>
  );
}
