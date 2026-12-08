import { ConcurrencySettings } from './ConcurrencySettings';

export function SystemConfigPanel() {
  return (
    <div className="system-config-layout" data-testid="system-config-page">
      <ConcurrencySettings />
    </div>
  );
}
