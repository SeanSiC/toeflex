export type WebHealth = Readonly<{
  service: 'toeflex-web';
  status: 'ok';
  version: '0.1.0';
}>;

const HEALTH: WebHealth = Object.freeze({
  service: 'toeflex-web',
  status: 'ok',
  version: '0.1.0',
});

export function getWebHealth(): WebHealth {
  return HEALTH;
}
