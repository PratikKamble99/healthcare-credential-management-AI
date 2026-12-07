import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import { useMyCredentials } from "../api/myCredentials";
import { CredentialTable } from "../CredentialTable";

/** Nurse home (PRD US-5.2): own credentials, status and days to expiry. */
export function MyCredentialsPage() {
  const credentials = useMyCredentials();
  return (
    <section className="space-y-4 p-6">
      <h1 className="text-xl font-semibold">My credentials</h1>
      {credentials.isPending ? (
        <LoadingState label="Loading your credentials" />
      ) : credentials.isError ? (
        <ErrorState onRetry={() => void credentials.refetch()} />
      ) : (
        <CredentialTable items={credentials.data.items} />
      )}
    </section>
  );
}
