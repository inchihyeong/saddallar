const decodeBase64Url = (value: string): string => {
  const base64 = value.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, "=");

  const bytes = Uint8Array.from(atob(padded), (char) => char.charCodeAt(0));
  return new TextDecoder().decode(bytes);
};

const getExpiresAt = (token: string): number | null => {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;

    const { exp } = JSON.parse(decodeBase64Url(payload)) as { exp?: number };
    return typeof exp === "number" ? exp * 1000 : null;
  } catch {
    return null;
  }
};

export const isTokenExpired = (token: string): boolean => {
  const expiresAt = getExpiresAt(token);
  return expiresAt !== null && expiresAt <= Date.now();
};
