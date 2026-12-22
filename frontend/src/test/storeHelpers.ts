/** Test helpers to put the singleton store into a known state. */
import { useVaultStore } from '@/store/useVaultStore';
import { MockLogRepository } from '@/services/mockLogRepository';
import { apiLogRepository } from '@/services/apiLogRepository';
import { clearStoredApiKey } from '@/services/session';
import { INITIAL_MOCK_LOGS } from '@/data/mockLogs';

const initialState = useVaultStore.getState();

/** Fresh store with instant demo data (no fake latency, no visual sweep delay). */
export function resetStoreForDemo(): MockLogRepository {
  clearStoredApiKey();
  const repo = new MockLogRepository(INITIAL_MOCK_LOGS, { delayMs: 0 });
  useVaultStore.setState({ ...initialState, scanStepMs: 0 }, true);
  useVaultStore.getState().setRepository(repo);
  return repo;
}

/** Fresh store talking to the (fetch-mocked) live API. The cinematic is marked as already seen. */
export function resetStoreForLive(): void {
  clearStoredApiKey();
  useVaultStore.setState(
    {
      ...initialState,
      scanStepMs: 0,
      villainPlayed: true,
      repository: apiLogRepository,
      dataMode: 'live',
      isBackendConnected: true,
    },
    true,
  );
}
