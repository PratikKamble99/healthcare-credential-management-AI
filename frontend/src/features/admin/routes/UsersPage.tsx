import { useState } from "react";
import { Link } from "react-router";

import { ErrorState } from "../../../shared/ErrorState";
import { LoadingState } from "../../../shared/LoadingState";
import { ROLE_LABELS, type Role } from "../../account/useMe";
import { type UserFilters, type UserStatus, useUsers } from "../api/users";
import { formatDateTime, STATUS_LABELS } from "../labels";

const NO_FILTERS: UserFilters = { q: "", role: "", status: "" };

function Filters({ onApply }: { onApply: (filters: UserFilters) => void }) {
  const [draft, setDraft] = useState(NO_FILTERS);
  return (
    <form
      role="search"
      className="flex flex-wrap items-end gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        onApply({ ...draft, q: draft.q.trim() });
      }}
    >
      <label className="text-sm">
        Name or email
        <input
          value={draft.q}
          onChange={(e) => {
            setDraft({ ...draft, q: e.target.value });
          }}
          className="mt-1 block rounded border border-slate-300 px-2 py-1"
        />
      </label>
      <label className="text-sm">
        Role
        <select
          value={draft.role}
          onChange={(e) => {
            setDraft({ ...draft, role: e.target.value as Role | "" });
          }}
          className="mt-1 block rounded border border-slate-300 px-2 py-1"
        >
          <option value="">All roles</option>
          {Object.entries(ROLE_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="text-sm">
        Status
        <select
          value={draft.status}
          onChange={(e) => {
            setDraft({ ...draft, status: e.target.value as UserStatus | "" });
          }}
          className="mt-1 block rounded border border-slate-300 px-2 py-1"
        >
          <option value="">All statuses</option>
          {Object.entries(STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <button
        type="submit"
        className="rounded border border-slate-400 px-3 py-1"
      >
        Apply
      </button>
    </form>
  );
}

function UserTable({ filters }: { filters: UserFilters }) {
  const users = useUsers(filters);
  if (users.isPending) return <LoadingState label="Loading users" />;
  if (users.isError) {
    return <ErrorState onRetry={() => void users.refetch()} />;
  }
  const items = users.data.pages.flatMap((page) => page.items);
  if (items.length === 0) {
    return <p className="py-6 text-slate-600">No users match.</p>;
  }
  return (
    <>
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b">
            <th className="py-2">Name</th>
            <th>Email</th>
            <th>Role</th>
            <th>Status</th>
            <th>Last sign-in</th>
          </tr>
        </thead>
        <tbody>
          {items.map((user) => (
            <tr key={user.id} className="border-b">
              <td className="py-2">
                <Link to={`users/${user.id}`} className="underline">
                  {user.display_name}
                </Link>
              </td>
              <td>{user.email}</td>
              <td>{ROLE_LABELS[user.role]}</td>
              <td>{STATUS_LABELS[user.status]}</td>
              <td>{formatDateTime(user.last_login_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {users.hasNextPage && (
        <button
          type="button"
          disabled={users.isFetchingNextPage}
          onClick={() => void users.fetchNextPage()}
          className="mt-4 rounded border border-slate-400 px-3 py-1"
        >
          {users.isFetchingNextPage ? "Loading…" : "Load more"}
        </button>
      )}
    </>
  );
}

export function UsersPage() {
  const [filters, setFilters] = useState(NO_FILTERS);
  return (
    <section className="space-y-4 p-6">
      <div className="flex items-center">
        <h1 className="text-xl font-semibold">Users</h1>
        <Link
          to="users/new"
          className="ml-auto rounded bg-slate-800 px-3 py-1.5 text-white"
        >
          Add user
        </Link>
      </div>
      <Filters onApply={setFilters} />
      <UserTable filters={filters} />
    </section>
  );
}
