import { RequireRole } from "@/components/admin/require-role";
import { MonthlyCharges } from "@/components/admin/finance/monthly-charges";

export default function MonthlyChargesPage() {
  return (
    <RequireRole roles={["SUPER_ADMIN", "COMPTABLE"]}>
      <MonthlyCharges />
    </RequireRole>
  );
}
