import React from "react";
import { Button } from "@fluentui/react-components";
import { toast } from "react-toastify";

import { useDevicesQuery, useDeviceSignOut, useOtherDevicesSignOut } from "../../Services/accountSecurity";
import { PageSection } from "../../shared/components";
import { formatDate } from "../../shared/format";

const PLACES = { web: "Website", android: "Android app", ios: "iPhone app" };

export default function SignedInDevices() {
  const devices = useDevicesQuery();
  const signOut = useDeviceSignOut();
  const signOutOthers = useOtherDevicesSignOut();
  const items = devices.data?.items || [];
  const others = items.some((item) => !item.current) || devices.data?.older_sign_in;
  const busy = signOut.isPending || signOutOthers.isPending;

  const run = async (action, value, message) => {
    try { await action.mutateAsync(value); toast.success(message); }
    catch (error) { toast.error(error.message || "Could not sign out that device."); }
  };

  return (
    <PageSection
      className="dwella-security-overview"
      title="Signed-in devices"
      note="Signing out on one device leaves the others signed in."
      actions={others ? <Button disabled={busy} onClick={() => run(signOutOthers, undefined, "Your other devices are signed out.")}>Sign out other devices</Button> : null}
    >
      {devices.isError ? <p role="alert">Could not load your devices. <Button appearance="transparent" onClick={() => devices.refetch()}>Try again</Button></p> : null}
      {devices.isPending ? <p role="status">Loading your devices…</p> : null}
      <ul className="dwella-device-list">
        {items.map((item) => (
          <li key={item.id}>
            <div>
              <strong>{item.name}</strong>
              <span>{PLACES[item.platform]}{item.current ? ", this device" : `, last used ${formatDate(new Date(item.last_used_at))}`}</span>
            </div>
            {item.current ? null : <Button size="small" disabled={busy} aria-label={`Sign out ${item.name}`} onClick={() => run(signOut, item.id, `${item.name} is signed out.`)}>Sign out</Button>}
          </li>
        ))}
        {devices.data?.older_sign_in ? <li><div><strong>Earlier sign-in</strong><span>From before devices were listed here</span></div></li> : null}
      </ul>
    </PageSection>
  );
}
