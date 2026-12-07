import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api/client";

import { ReauthProvider, useReauthGuard } from "./reauth";

const reauthWithPassword = vi.fn();
let methods = ["password"];

vi.mock("next/navigation", () => ({ usePathname: () => "/settings/permissions" }));
vi.mock("@/lib/api/hooks", () => ({
  reauthWithPassword: (password: string) => reauthWithPassword(password),
  useMe: () => ({ isPending: false, data: { sign_in_methods: methods } }),
  useProviders: () => ({ data: ["google"] }),
}));

const reauthRequired = () =>
  new ApiError({ status: 403, title: "Forbidden", code: "REAUTH_REQUIRED", detail: "Please confirm" });

function Harness({ action }: { action: () => Promise<string> }) {
  const guard = useReauthGuard();
  const [result, setResult] = useState("idle");
  return (
    <button
      onClick={() =>
        guard(action).then(setResult, (e: unknown) => setResult(e instanceof ApiError ? `error:${e.problem.code}` : "error"))
      }
    >
      {result}
    </button>
  );
}

describe("ReauthProvider", () => {
  beforeEach(() => {
    reauthWithPassword.mockReset();
    methods = ["password"];
  });

  it("asks for the password on REAUTH_REQUIRED, then retries the action once", async () => {
    const action = vi.fn().mockRejectedValueOnce(reauthRequired()).mockResolvedValueOnce("done");
    reauthWithPassword.mockResolvedValue(undefined);
    render(<ReauthProvider><Harness action={action} /></ReauthProvider>);

    fireEvent.click(screen.getByRole("button", { name: "idle" }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm it's you" });
    expect(dialog).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    await screen.findByRole("button", { name: "done" });
    expect(reauthWithPassword).toHaveBeenCalledWith("correct horse");
    expect(action).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps the dialog open on a wrong password, and gives the original error on cancel", async () => {
    const action = vi.fn().mockRejectedValue(reauthRequired());
    reauthWithPassword.mockRejectedValue(new ApiError({ status: 401, title: "x", code: "INVALID_CREDENTIALS" }));
    render(<ReauthProvider><Harness action={action} /></ReauthProvider>);

    fireEvent.click(screen.getByRole("button", { name: "idle" }));
    fireEvent.change(await screen.findByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That password is not correct.");

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await screen.findByRole("button", { name: "error:REAUTH_REQUIRED" });
    expect(action).toHaveBeenCalledTimes(1);
  });

  it("offers Google, returning to the current page, for accounts without a password", async () => {
    methods = ["google"];
    render(<ReauthProvider><Harness action={vi.fn().mockRejectedValue(reauthRequired())} /></ReauthProvider>);
    fireEvent.click(screen.getByRole("button", { name: "idle" }));
    const link = await screen.findByRole("link", { name: "Confirm with Google" });
    expect(link).toHaveAttribute("href", "/api/v1/auth/google/start?intent=reauth&next=%2Fsettings%2Fpermissions");
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
  });

  it("passes other errors through without asking", async () => {
    const action = vi.fn().mockRejectedValue(new ApiError({ status: 409, title: "x", code: "CONFLICT" }));
    render(<ReauthProvider><Harness action={action} /></ReauthProvider>);
    fireEvent.click(screen.getByRole("button", { name: "idle" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "error:CONFLICT" })).toBeInTheDocument());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
