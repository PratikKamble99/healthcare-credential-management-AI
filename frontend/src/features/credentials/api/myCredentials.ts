import { useQuery } from "@tanstack/react-query";

import { unwrap, useApi } from "../../../api/client";

export const credentialKeys = {
  mine: ["credentials", "mine"] as const,
};

/** The signed-in nurse's own credentials, soonest expiry first. */
export function useMyCredentials() {
  const api = useApi();
  return useQuery({
    queryKey: credentialKeys.mine,
    queryFn: async () => unwrap(await api.GET("/v1/me/credentials")),
  });
}
