import { describe, expect, it } from 'vitest';
import { getWebHealth } from './health';

describe('getWebHealth', () => {
  it('returns a stable, healthy web-shell snapshot', () => {
    expect(getWebHealth()).toEqual({
      service: 'toeflex-web',
      status: 'ok',
      version: '0.1.0',
    });
    expect(getWebHealth()).toBe(getWebHealth());
  });
});
