import { ManagersOnly } from "@/components/app-shell";
import { EmployeesView } from "@/components/views/employees";

/** The manager's Employees page of the web app. */
export default function EmployeesPage() {
  return <ManagersOnly><EmployeesView /></ManagersOnly>;
}
