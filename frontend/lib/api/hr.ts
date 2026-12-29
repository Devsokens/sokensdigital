import { apiFetch } from "@/lib/api/client";
import type {
  AuditLogEntry,
  Contract,
  Department,
  EmployeeProfile,
  Paginated,
  Payslip,
  Role,
  UserBrief,
} from "@/lib/api/types";

export function listEmployees() {
  return apiFetch<Paginated<EmployeeProfile>>("/api/v1/hr/employees/");
}

export function getEmployee(id: string) {
  return apiFetch<EmployeeProfile>(`/api/v1/hr/employees/${id}/`);
}

export function createEmployee(data: {
  user_id: string;
  position: string;
  hire_date?: string;
  gross_monthly_salary?: string;
}) {
  return apiFetch<EmployeeProfile>("/api/v1/hr/employees/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function provisionUser(data: {
  email: string;
  password: string;
  first_name: string;
  last_name: string;
  avatar_url?: string;
  /** Décision du 10/09/2026 : un employé peut cumuler plusieurs rôles dès
   * sa création — au moins un est requis. */
  roles: string[];
  department_id?: string;
}) {
  return apiFetch<UserBrief>("/api/v1/users/provision/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateEmployee(id: string, data: Partial<{
  position: string;
  hire_date: string;
  gross_monthly_salary: string;
  status: string;
}>) {
  return apiFetch<EmployeeProfile>(`/api/v1/hr/employees/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function addContract(employeeId: string, data: Omit<Contract, "id" | "employee" | "created_at">) {
  return apiFetch<Contract>(`/api/v1/hr/employees/${employeeId}/contracts/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function addPayslip(employeeId: string, data: Omit<Payslip, "id" | "employee" | "created_at">) {
  return apiFetch<Payslip>(`/api/v1/hr/employees/${employeeId}/payslips/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function listDepartments() {
  return apiFetch<Paginated<Department>>("/api/v1/departments/");
}

export function getDepartment(id: string) {
  return apiFetch<Department>(`/api/v1/departments/${id}/`);
}

export function createDepartment(data: { name: string; description?: string; color?: string }) {
  return apiFetch<Department>("/api/v1/departments/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateDepartment(id: string, data: Partial<{ name: string; description: string; color: string }>) {
  return apiFetch<Department>(`/api/v1/departments/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteDepartment(id: string) {
  return apiFetch<void>(`/api/v1/departments/${id}/`, { method: "DELETE" });
}

/** Désigne ou retire le gérant — Super-Admin uniquement (403 sinon). */
export function setUserGerant(userId: string, isGerant: boolean) {
  return apiFetch<UserBrief>(`/api/v1/users/${userId}/gerant/`, {
    method: "POST",
    body: JSON.stringify({ is_gerant: isGerant }),
  });
}

/** Désigne ou retire le Responsable Comptabilité & Finance — Super-Admin uniquement. */
export function setUserRcf(userId: string, isRcf: boolean) {
  return apiFetch<UserBrief>(`/api/v1/users/${userId}/rcf/`, {
    method: "POST",
    body: JSON.stringify({ is_rcf: isRcf }),
  });
}

export function listUsers() {
  return apiFetch<Paginated<UserBrief>>("/api/v1/users/");
}

export function setUserRole(userId: string, data: { roles: string[]; department_id?: string | null }) {
  return apiFetch<UserBrief>(`/api/v1/users/${userId}/role/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

/** Révoque l'accès plateforme d'un employé — Super-Admin only. Désactive
 * (jamais de suppression réelle : préserve l'historique audit/finance
 * rattaché à ce user_id), voir backend/core/views.py::DeactivateUserView. */
/** Supprime le compte plateforme (connexion, rôles) — la fiche employé reste. */
export function deleteUserAccount(userId: string) {
  // `confirm=SUPPRIMER` : 3e confirmation de l'écran, exigée par l'API.
  return apiFetch<void>(`/api/v1/users/${userId}/account/?confirm=SUPPRIMER`, { method: "DELETE" });
}

/** Supprime la fiche employé ET son compte utilisateur. */
export function deleteEmployee(id: string) {
  return apiFetch<void>(`/api/v1/hr/employees/${id}/`, { method: "DELETE" });
}

export function deactivateUser(userId: string) {
  return apiFetch<UserBrief>(`/api/v1/users/${userId}/deactivate/`, { method: "POST" });
}

export interface AuditLogFilters {
  department?: string;
  module?: string;
  action?: string;
  entity_type?: string;
  date_from?: string;
  date_to?: string;
  search?: string;
  page?: number;
}

export function listAuditLogs(filters: AuditLogFilters = {}) {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) if (value !== undefined && value !== "") qs.set(key, String(value));
  const query = qs.toString();
  return apiFetch<Paginated<AuditLogEntry>>(`/api/v1/audit-logs/${query ? `?${query}` : ""}`);
}

export function getAuditLogFacets() {
  return apiFetch<{ modules: string[]; actions: string[]; entity_types: string[] }>("/api/v1/audit-logs/facets/");
}

export function listRoles() {
  return apiFetch<Paginated<Role>>("/api/v1/roles/");
}

export function updateRolePermissions(roleId: string, permissions: Record<string, string[]>) {
  return apiFetch<Role>(`/api/v1/roles/${roleId}/`, {
    method: "PATCH",
    body: JSON.stringify({ permissions }),
  });
}

/** Surcharge les permissions d'UNE personne précisément — indépendant des
 * autres utilisateurs ayant le même rôle (contrairement à
 * updateRolePermissions, qui édite le rôle partagé). Voir
 * backend/core/views.py::SetUserPermissionsView. */
export function setUserPermissions(userId: string, permissions: Record<string, string[]>) {
  return apiFetch<UserBrief>(`/api/v1/users/${userId}/permissions/`, {
    method: "PATCH",
    body: JSON.stringify({ permissions }),
  });
}

export function getUserPermissions(userId: string) {
  return apiFetch<{ permissions: Record<string, string[]> }>(`/api/v1/users/${userId}/permissions/`);
}

/** Définit/réinitialise le mot de passe Firebase Auth de n'importe quel
 * utilisateur — Super-Admin only, voir
 * backend/core/views.py::SetUserPasswordView. */
export function setUserPassword(userId: string, password: string) {
  return apiFetch<void>(`/api/v1/users/${userId}/set-password/`, {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}
