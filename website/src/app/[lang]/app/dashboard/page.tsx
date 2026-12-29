import { ManagersOnly } from "@/components/app-shell";
import { DashboardView } from "@/components/views/dashboard";

/** The manager's Reports page of the web app (the real work is in DashboardView). */
export default function DashboardPage() {
  return <ManagersOnly><DashboardView /></ManagersOnly>;
}
