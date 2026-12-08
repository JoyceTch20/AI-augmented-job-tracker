"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useReauthGuard } from "@/components/reauth";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label } from "@/components/ui/input";
import { deleteAccount, useExport } from "@/lib/api/account";
import { describeError } from "@/lib/api/client";
import { useMe } from "@/lib/api/hooks";

export default function PrivacyPage() {
  const me = useMe();
  const exporter = useExport();
  const guard = useReauthGuard();
  const router = useRouter();
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const email = me.data?.email ?? "";
  const matches = confirm.trim().toLowerCase() === email.toLowerCase() && email !== "";

  const onDelete = async () => {
    setError(null);
    setDeleting(true);
    try {
      await guard(() => deleteAccount(confirm));
      qc.clear();
      router.replace("/login?deleted=1");
    } catch (e) {
      setError(e);
      setDeleting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Your data</h1>
        <p className="text-sm text-slate-600">Take a copy of everything CareerPilot holds about you, or delete it all.</p>
      </div>

      <Card className="space-y-3">
        <h2 className="font-medium">Export</h2>
        <p className="text-sm text-slate-600">
          A ZIP file with every record about you (profile, background, jobs, documents, applications, history,
          activity) as JSON, plus the files you uploaded and the PDFs made for you. Your password and session
          secrets are left out.
        </p>
        <Button variant="secondary" disabled={exporter.isPending} onClick={() => exporter.mutate()}>
          {exporter.isPending ? "Preparing the file…" : "Download my data"}
        </Button>
        {exporter.isSuccess && (
          <p role="status" className="text-sm text-emerald-800">
            Downloaded {exporter.data}.
          </p>
        )}
        {exporter.error && (
          <p role="alert" className="text-sm text-red-700">
            {describeError(exporter.error)}
          </p>
        )}
      </Card>

      <Card className="space-y-3 border-red-200">
        <h2 className="font-medium text-red-800">Delete my account</h2>
        <p className="text-sm text-slate-700">
          This deletes your account and everything in it right away: profile, background, uploaded files, jobs, CVs
          and letters, applications, notes and interviews. It cannot be undone. Download your data first if you want
          to keep a copy.
        </p>
        <p className="text-xs text-slate-500">
          The activity log keeps its entries under an anonymous id, as security records.
        </p>
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (matches) void onDelete();
          }}
        >
          <Label htmlFor="confirm-email">Type your email address ({email}) to confirm</Label>
          <Input
            id="confirm-email"
            autoComplete="off"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className="max-w-sm"
          />
          <Button type="submit" variant="danger" disabled={!matches || deleting}>
            {deleting ? "Deleting…" : "Delete my account and all my data"}
          </Button>
        </form>
        {error !== null && (
          <p role="alert" className="text-sm text-red-700">
            {describeError(error)}
          </p>
        )}
      </Card>
    </div>
  );
}
