import { useEffect, type ReactNode } from "react";
import { Navigate, NavLink, Outlet, Route, Routes } from "react-router";

import { ApiError } from "../api/client";
import { useAuth } from "../auth/context";
import {
  AccountStatePage,
  ACCOUNT_STATES,
} from "../features/account/AccountStatePage";
import { ROLE_LABELS, type Role, useMe } from "../features/account/useMe";
import { AdminRoutes } from "../features/admin/routes/AdminRoutes";
import { MyCredentialsPage } from "../features/credentials/routes/MyCredentialsPage";
import { EmployeeRoutes } from "../features/employees/routes/EmployeeRoutes";
import { JobRolesPage } from "../features/requirements/routes/JobRolesPage";
import { RequirementsPage } from "../features/requirements/routes/RequirementsPage";
import { ErrorState } from "../shared/ErrorState";
import { LoadingState } from "../shared/LoadingState";
import { NoAccess, NotFound } from "../shared/Message";

const AREA_PATHS: Record<Role, string> = {
  hr: "/hr",
  nurse: "/nurse",
  compliance_officer: "/compliance",
  admin: "/admin",
};

const WORKSPACES: Record<Role, ReactNode> = {
  hr: <EmployeeRoutes canOnboard />,
  nurse: (
    <Routes>
      <Route index element={<MyCredentialsPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  ),
  compliance_officer: (
    <Routes>
      <Route path="required-credentials">
        <Route index element={<JobRolesPage />} />
        <Route path=":jobRole" element={<RequirementsPage />} />
      </Route>
      <Route path="*" element={<EmployeeRoutes canOnboard={false} />} />
    </Routes>
  ),
  admin: <AdminRoutes />,
};

/** Header links per role area. */
const NAV: Record<Role, [string, string][]> = {
  hr: [["Employees", "/hr"]],
  nurse: [["My credentials", "/nurse"]],
  compliance_officer: [
    ["Employees", "/compliance"],
    ["Required credentials", "/compliance/required-credentials"],
  ],
  admin: [["Users", "/admin"]],
};

function SignInAgain() {
  const auth = useAuth();
  useEffect(() => {
    void auth.signIn();
  }, [auth]);
  return <LoadingState label="Signing in" />;
}

/** Loads the signed-in user, then shows the page; refused accounts go to their own page. */
function SignedInShell() {
  const me = useMe();
  const auth = useAuth();
  if (me.isPending) return <LoadingState />;
  if (me.isError) {
    const error = me.error;
    if (error instanceof ApiError && error.status === 401)
      return <SignInAgain />;
    if (
      error instanceof ApiError &&
      error.code &&
      Object.hasOwn(ACCOUNT_STATES, error.code)
    ) {
      return <Navigate to={`/account/${error.code}`} replace />;
    }
    return <ErrorState onRetry={() => void me.refetch()} />;
  }
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="flex items-center gap-4 border-b bg-white px-6 py-3">
        <NavLink to={AREA_PATHS[me.data.role]} className="font-semibold">
          Healthcare Credentials
        </NavLink>
        <nav aria-label="Main" className="flex gap-4 text-sm">
          {NAV[me.data.role].map(([label, path]) => (
            <NavLink
              key={path}
              to={path}
              end
              className={({ isActive }) => (isActive ? "underline" : "")}
            >
              {label}
            </NavLink>
          ))}
        </nav>
        <span className="ml-auto text-sm text-slate-600">
          {me.data.display_name} · {ROLE_LABELS[me.data.role]}
        </span>
        <button
          type="button"
          onClick={() => void auth.signOut()}
          className="text-sm underline"
        >
          Sign out
        </button>
      </header>
      <main className="mx-auto max-w-6xl">
        <Outlet />
      </main>
    </div>
  );
}

function RoleHome() {
  const { data } = useMe();
  return data ? <Navigate to={AREA_PATHS[data.role]} replace /> : null;
}

/** Hides another role's screens. The API enforces access regardless. */
function RoleGate({ role, children }: { role: Role; children: ReactNode }) {
  const { data } = useMe();
  return data?.role === role ? children : <NoAccess />;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/account/:state" element={<AccountStatePage />} />
      <Route element={<SignedInShell />}>
        <Route index element={<RoleHome />} />
        {(Object.keys(AREA_PATHS) as Role[]).map((role) => (
          <Route
            key={role}
            path={`${AREA_PATHS[role]}/*`}
            element={<RoleGate role={role}>{WORKSPACES[role]}</RoleGate>}
          />
        ))}
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
