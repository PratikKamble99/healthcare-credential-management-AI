import { Route, Routes } from "react-router";

import { NotFound } from "../../../shared/Message";
import { EmployeeDetailPage } from "./EmployeeDetailPage";
import { EmployeesPage } from "./EmployeesPage";
import { OnboardEmployeePage } from "./OnboardEmployeePage";

/** Employee screens inside a role area. Only HR onboards; the API enforces it too. */
export function EmployeeRoutes({ canOnboard }: { canOnboard: boolean }) {
  return (
    <Routes>
      <Route index element={<EmployeesPage canOnboard={canOnboard} />} />
      {canOnboard && (
        <Route path="employees/new" element={<OnboardEmployeePage />} />
      )}
      <Route path="employees/:employeeId" element={<EmployeeDetailPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
