"use client";
import Link from "next/link";
import { type FormEvent, useEffect, useState } from "react";
import { Stage } from "@/components/shell";
import { Button, Notice, PasswordField, useAction } from "@/components/ui";
import { post } from "@/lib/api";

export default function Invite() {
  const [token, setToken] = useState<string | null>(null), [done, setDone] = useState<string | null>(null), a = useAction();
  useEffect(() => { setToken(location.hash.slice(1)); }, []);
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const password = new FormData(e.currentTarget).get("password");
    const r = await a.run(() => post<{ email: string }>("/auth/invites/accept", { token, password }));
    if (r) { history.replaceState(null, "", "/invite"); setDone(r.email); }
  };
  return (
    <Stage title="Welcome">
      {done ? <><h2 className="big !text-4xl">You are an administrator</h2><p className="mt-3 mb-6 text-dim">Sign in with <b className="text-fg">{done}</b> and the password you just chose.</p><Link href="/login" className="btn btn-primary inline-flex min-h-12 items-center rounded-full px-7 text-base font-bold">Sign in</Link></>
        : <><h2 className="big !text-4xl">Accept your invitation</h2>
          {token === "" ? <Notice>This link is incomplete. Open the full link you were sent, or ask for a new one.</Notice>
            : <form onSubmit={submit} className="space-y-4"><p className="text-dim">Choose a password for your administrator account.</p><PasswordField hint="At least 12 characters. A few unrelated words work well." />{a.error && <Notice>{a.error}</Notice>}<Button tone="primary" className="min-h-14 w-full text-lg" disabled={a.busy || !token}>{a.busy ? "Creating…" : "Create account"}</Button></form>}</>}
    </Stage>
  );
}
