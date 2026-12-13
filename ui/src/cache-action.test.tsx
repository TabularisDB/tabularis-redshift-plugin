// @vitest-environment jsdom
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';

const {prepare, showInfo, showError} = vi.hoisted(() => ({
  prepare: vi.fn(),
  showInfo: vi.fn(),
  showError: vi.fn(),
}));

vi.mock('@tabularis/plugin-api', () => ({
  defineSlot: (_name: string, component: unknown) => ({component}),
  usePluginAccount: () => ({connections: [{id: 'saved-a'}, {id: 'saved-b'}], prepare}),
  usePluginToast: () => ({showInfo, showError}),
}));

import CacheAction from './cache-action';

beforeEach(() => {
  vi.resetAllMocks();
  prepare.mockResolvedValue({cleared: true});
});
afterEach(cleanup);

function slot(driver: string, connectionId: string) {
  return <CacheAction pluginId="amazon-redshift" context={{driver, connectionId}} />;
}

it('appears only for an active saved Redshift connection', () => {
  const view = render(slot('amazon-redshift', ''));
  expect(screen.queryByRole('button')).toBeNull();
  view.rerender(slot('postgresql', 'saved-a'));
  expect(screen.queryByRole('button')).toBeNull();
  view.rerender(slot('amazon-redshift', 'unsaved'));
  expect(screen.queryByRole('button')).toBeNull();
  view.rerender(slot('amazon-redshift', 'saved-a'));
  expect(screen.getByRole('button', {name: 'Clear schema cache'})).toBeTruthy();
});

it('clears only the selected connection and asks the user to refresh', async () => {
  const view = render(slot('amazon-redshift', 'saved-a'));
  view.rerender(slot('amazon-redshift', 'saved-b'));
  fireEvent.click(screen.getByRole('button', {name: 'Clear schema cache'}));
  expect(prepare).toHaveBeenCalledExactlyOnceWith('redshift_clear_schema_cache', {connection_id: 'saved-b'});
  await waitFor(() => expect(showInfo).toHaveBeenCalledWith(
    'Redshift schema cache cleared. Refresh the explorer to reload metadata.',
  ));
});

it('reports a failure without inviting the user to refresh', async () => {
  prepare.mockRejectedValue(new Error('cache is unavailable'));
  render(slot('amazon-redshift', 'saved-a'));
  const button = screen.getByRole<HTMLButtonElement>('button', {name: 'Clear schema cache'});
  fireEvent.click(button);
  expect(button.disabled).toBe(true);
  await waitFor(() => expect(showError).toHaveBeenCalledWith('Could not clear the local Redshift schema cache.'));
  expect(showInfo).not.toHaveBeenCalled();
  expect(button.disabled).toBe(false);
});
