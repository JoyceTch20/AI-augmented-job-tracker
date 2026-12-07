import { Suspense } from "react";

import { AuthForm } from "@/components/auth-form";

export default function RegisterPage() {
  // AuthForm reads ?next= and ?error= (useSearchParams needs a Suspense boundary).
  return (
    <Suspense fallback={null}>
      <AuthForm mode="register" />
    </Suspense>
  );
}
