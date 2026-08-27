export function connectionButtonDisabled(status: string, busy: boolean, updateRequired: boolean): boolean {
  const pending = !["stopped", "connected", "error"].includes(status);
  return busy || pending || (updateRequired && status !== "connected");
}
