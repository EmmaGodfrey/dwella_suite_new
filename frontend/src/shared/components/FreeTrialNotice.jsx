import React, { useState } from "react";
import { Button } from "@fluentui/react-components";
import { Dismiss20Regular } from "@fluentui/react-icons";
import { usePublicConfiguration } from "../../Services/runtimeSettings";
import { getUserAccess } from "../access";
import { freeTrialCopy } from "../freeTrial";
import "./freeTrialNotice.scss";

const PRICES_URL = "https://dwella.properties/#pricing";
const DISMISSED_KEY = "dwella_free_trial_dismissed";

const Copy = ({ copy }) => (
  <p>
    <strong>{copy.title}.</strong> {copy.body}{" "}
    <a href={PRICES_URL} target="_blank" rel="noreferrer">See planned prices</a>
  </p>
);

/** On the create-account page, before anyone enters their details. */
export function FreeTrialNote() {
  const copy = freeTrialCopy(usePublicConfiguration().data);
  return copy ? <div className="dwella-free-trial is-note"><Copy copy={copy} /></div> : null;
}

/**
 * Above every page for property admins, who will hold the subscription. Closing
 * it lasts until the planned date changes, so a new date is always seen.
 */
export default function FreeTrialBanner({ user }) {
  const admin = getUserAccess(user).role === "landlord";
  const copy = freeTrialCopy(usePublicConfiguration({ enabled: admin }).data);
  const [dismissed, setDismissed] = useState(() => localStorage.getItem(DISMISSED_KEY));
  if (!admin || !copy) return null;
  const mark = `${user.id ?? user.email}:${copy.key}`;
  if (dismissed === mark) return null;
  return (
    <section className="dwella-free-trial is-banner" aria-label="Free trial">
      <Copy copy={copy} />
      <Button
        appearance="subtle"
        icon={<Dismiss20Regular />}
        aria-label="Close free trial message"
        onClick={() => {
          localStorage.setItem(DISMISSED_KEY, mark);
          setDismissed(mark);
        }}
      />
    </section>
  );
}
