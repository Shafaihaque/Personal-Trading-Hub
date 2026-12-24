/** Dollar amount with the minus sign in front of the "$" (-$54.49, not $-54.49).
 *  With `signed`, gains also get a "+". Values that round to zero get no sign. */
export function money(value: number, { signed = false } = {}): string {
  const rounded = Math.round(value * 100) / 100;
  const text = Math.abs(rounded).toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const sign = rounded < 0 ? "-" : signed && rounded > 0 ? "+" : "";
  return `${sign}$${text}`;
}
