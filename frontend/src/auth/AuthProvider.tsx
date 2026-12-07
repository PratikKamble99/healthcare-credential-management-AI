import type { User, UserManager } from "oidc-client-ts";
import { type ReactNode, useEffect, useMemo, useState } from "react";

import { LoadingState } from "../shared/LoadingState";
import { ErrorState } from "../shared/ErrorState";
import { type Auth, AuthContext } from "./context";
import { CALLBACK_PATH, safeReturnPath } from "./oidc";

const started = new WeakMap<UserManager, Promise<User | null>>();

function currentPath(): string {
  const { pathname, search, hash } = window.location;
  return pathname + search + hash;
}

/** Finish a sign-in coming back from the provider, reuse a signed-in user, or send the
 * browser to the provider. Runs once per manager (React may run effects twice). */
function start(manager: UserManager): Promise<User | null> {
  let promise = started.get(manager);
  if (!promise) {
    promise = (async () => {
      if (window.location.pathname === CALLBACK_PATH) {
        const user = await manager.signinRedirectCallback();
        window.history.replaceState(null, "", safeReturnPath(user.state));
        return user;
      }
      const user = await manager.getUser();
      if (user && !user.expired) return user;
      await manager.signinRedirect({ state: currentPath() });
      return null; // the browser is leaving for the identity provider
    })();
    started.set(manager, promise);
  }
  return promise;
}

export function AuthProvider({
  manager,
  children,
}: {
  manager: UserManager;
  children: ReactNode;
}) {
  const [user, setUser] = useState<User | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    start(manager).then(
      (signedIn) => {
        if (active && signedIn) setUser(signedIn);
      },
      () => {
        if (active) setFailed(true);
      },
    );
    const offLoaded = manager.events.addUserLoaded(setUser);
    // A refresh that fails (e.g. the provider session ended): sign in again.
    const offRenewError = manager.events.addSilentRenewError(() => {
      void manager.signinRedirect({ state: currentPath() });
    });
    return () => {
      active = false;
      offLoaded();
      offRenewError();
    };
  }, [manager]);

  const auth = useMemo<Auth>(
    () => ({
      // Read from the manager each time, so a silently renewed token is used at once.
      accessToken: async () => (await manager.getUser())?.access_token ?? "",
      signIn: () => manager.signinRedirect({ state: currentPath() }),
      signOut: async () => {
        const idToken = (await manager.getUser())?.id_token;
        await manager.removeUser();
        await manager.signoutRedirect({ id_token_hint: idToken });
      },
    }),
    [manager],
  );

  if (failed) {
    return (
      <ErrorState
        title="Sign-in failed"
        message="We could not complete sign-in. Try again."
        onRetry={() => {
          window.location.assign("/");
        }}
      />
    );
  }
  if (!user) return <LoadingState label="Signing in" />;
  return <AuthContext value={auth}>{children}</AuthContext>;
}
