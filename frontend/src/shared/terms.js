/**
 * Whether the terms on screen are the ones this person ticked. The tick is kept
 * as the version it was given for, so newer terms arriving in the background
 * clear it instead of being accepted unseen.
 */
export const termsAccepted = (accepted, current) => Boolean(current) && accepted === current;
