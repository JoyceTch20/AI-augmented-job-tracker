"use client";

import { PermissionsTable } from "@/components/permissions-table";
import { isReauthRequired, useReauthGuard } from "@/components/reauth";
import { ApiError } from "@/lib/api/client";
import { usePermissions, useUpdatePermission } from "@/lib/api/hooks";

export default function PermissionsPage() {
  const policies = usePermissions();
  const update = useUpdatePermission(useReauthGuard());

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Permissions</h1>
      <p className="text-sm text-slate-600">
        Choose what CareerPilot may do on its own. Sending emails or submitting applications always needs your
        approval, whatever you choose here.
      </p>
      {update.error instanceof ApiError && !isReauthRequired(update.error) && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {update.error.message}
        </p>
      )}
      {policies.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {policies.data && (
        <PermissionsTable
          policies={policies.data}
          disabled={update.isPending}
          onChange={(action, mode) => update.mutate({ action, mode })}
        />
      )}
    </div>
  );
}
