import { Route, Routes } from "react-router";

import { NotFound } from "../../../shared/Message";
import { InviteUserPage } from "./InviteUserPage";
import { UserDetailPage } from "./UserDetailPage";
import { UsersPage } from "./UsersPage";

export function AdminRoutes() {
  return (
    <Routes>
      <Route index element={<UsersPage />} />
      <Route path="users/new" element={<InviteUserPage />} />
      <Route path="users/:userId" element={<UserDetailPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
