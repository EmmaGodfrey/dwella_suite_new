import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Button, Field, Input } from "@fluentui/react-components";
import { useRegistrationQuery } from "../Services/queries";
import { useRegisterMutation } from "../Services/mutations";
import { useFormErrors } from "../shared/useFormErrors";
import { termsAccepted } from "../shared/terms";
import AuthTour from "./AuthTour";
import TermsField from "./TermsField";
import { FreeTrialNote } from "../shared/components/FreeTrialNotice";

const names = ["first_name", "last_name", "email", "password", "confirm", "terms_version"];
export default function Signup() {
  const navigate = useNavigate();
  const registration = useRegistrationQuery();
  const [form, setForm] = useState({
    first_name: "",
    last_name: "",
    email: "",
    password: "",
    confirm: "",
  });
  const [accepted, setAccepted] = useState("");
  const termsVersion = registration.data?.terms_version;
  const { validate, fieldProps, clearError, showServerErrors } =
    useFormErrors();
  const mutation = useRegisterMutation({
    onSuccess: (data) => navigate("/verify-email", { replace: true, state: { deliveryFailed: data.verification_delivery?.sent === false } }),
    onError: (error) => {
      showServerErrors(error.data, names);
      // The terms changed while this page was open: fetch the new version and ask again.
      if (error.data?.terms_version) {
        setAccepted("");
        registration.refetch();
      }
    },
  });
  const submit = (event) => {
    event.preventDefault();
    if (
      !validate(
        {
          first_name: () =>
            form.first_name.trim() ? "" : "Enter your first name.",
          last_name: () =>
            form.last_name.trim() ? "" : "Enter your last name.",
          email: () =>
            /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim())
              ? ""
              : "Enter a valid email address.",
          password: () =>
            form.password.length >= 10 && !/^\d+$/.test(form.password)
              ? ""
              : "Use at least 10 characters, not all digits.",
          confirm: () =>
            form.password === form.confirm ? "" : "Passwords must match.",
          terms_version: () =>
            termsAccepted(accepted, termsVersion) ? "" : "Accept the terms to create your account.",
        },
        event.currentTarget,
      )
    )
      return;
    mutation.mutate({
      first_name: form.first_name.trim(),
      last_name: form.last_name.trim(),
      email: form.email.trim().toLowerCase(),
      password: form.password,
      terms_version: accepted,
    });
  };
  return (
    <main className="dwella-auth-page">
      <section className="dwella-auth-hero">
        <div className="dwella-auth-brand">
          <img src="/assets/images/logo/dwella-mark-white.png" alt="" />
          <span>Dwella</span>
        </div>
        <AuthTour />
        <img
          className="dwella-auth-watermark"
          src="/assets/images/logo/dwella-mark-white.png"
          alt=""
          aria-hidden="true"
        />
      </section>
      <section className="dwella-auth-panel">
        <form className="dwella-auth-form" onSubmit={submit} noValidate>
          <div className="dwella-auth-compact-brand">
            <img src="/assets/images/logo/dwella-mark.png" alt="" />
            <span>Dwella</span>
          </div>
          <header className="dwella-auth-heading">
            <h1>Create your account</h1>
            <p>Start managing your properties with Dwella.</p>
          </header>
          {registration.isLoading ? (
            <p role="status">Checking sign-up…</p>
          ) : registration.isError ? (
            <div role="alert">
              <p>Could not check registration.</p>
              <Button onClick={() => registration.refetch()}>Retry</Button>
            </div>
          ) : !registration.data.open ? (
            <p>
              New accounts are closed at the moment. Contact us through{" "}
              <a href="https://dwella.properties">dwella.properties</a> and
              we’ll let you know when they reopen.
            </p>
          ) : (
            <>
              <FreeTrialNote />
              <div className="dwella-auth-fields dwella-signup-fields">
                {[
                  ["first_name", "First name", "given-name"],
                  ["last_name", "Last name", "family-name"],
                  ["email", "Email address", "email"],
                  ["password", "Password", "new-password"],
                  ["confirm", "Confirm password", "new-password"],
                ].map(([name, label, autoComplete]) => (
                  <Field key={name} label={label} {...fieldProps(name)} className={`${!["first_name", "last_name"].includes(name) ? "dwella-field-wide" : ""} ${fieldProps(name).className || ""}`}>
                    <Input
                      name={name}
                      value={form[name]}
                      autoComplete={autoComplete}
                      type={
                        name === "email"
                          ? "email"
                          : ["password", "confirm"].includes(name)
                            ? "password"
                            : "text"
                      }
                      maxLength={
                        name === "email"
                          ? 150
                          : name === "password" || name === "confirm"
                            ? 128
                            : 150
                      }
                      onChange={(_, data) => {
                        setForm((old) => ({ ...old, [name]: data.value }));
                        clearError(name);
                      }}
                    />
                  </Field>
                ))}
              </div>
              <p className="dwella-muted-copy">
                Use a permanent email and a password of at least 10 characters.
              </p>
              <TermsField
                version={termsVersion}
                accepted={accepted}
                onChange={(version) => {
                  setAccepted(version);
                  clearError("terms_version");
                }}
                fieldProps={fieldProps("terms_version")}
              />
              {mutation.isError ? (
                <p role="alert">{mutation.error.message}</p>
              ) : null}
              <Button
                className="dwella-auth-submit"
                type="submit"
                appearance="primary"
                disabled={mutation.isPending}
              >
                {mutation.isPending ? "Creating account…" : "Create account"}
              </Button>
            </>
          )}
          <p className="dwella-auth-signup">
            Already have an account? <Link to="/login">Sign in</Link>
          </p>
        </form>
      </section>
    </main>
  );
}
