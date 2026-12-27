import { act, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import Dashboard from './Dashboard'

vi.mock('recharts', async () => {
  const Stub = ({ children }) => <div>{children}</div>
  const Empty = () => null
  return {
    ResponsiveContainer: Stub,
    AreaChart: Empty,
    Area: Empty,
    BarChart: Empty,
    Bar: Empty,
    PieChart: Empty,
    Pie: Empty,
    Cell: Empty,
    CartesianGrid: Empty,
    XAxis: Empty,
    YAxis: Empty,
    Tooltip: Empty,
  }
})

vi.mock('../services/api', () => ({
  extractApiError: (err, fallback = 'Backend unavailable') =>
    err?.response?.data?.error || err?.message || fallback,
  getStatistics: vi.fn(),
  getBins: vi.fn(),
  getRoutes: vi.fn(),
  getReadings: vi.fn(),
}))

import * as api from '../services/api'

const initialStats = {
  bins: {
    total: 30,
    active: 30,
    with_readings: 30,
    requiring_collection: 10,
    average_fill_level_pct: 49.82,
    priority_breakdown: { CRITICAL: 5, WARNING: 6, NORMAL: 19 },
  },
  vehicles: {
    total: 3,
    available: 3,
    total_available_capacity_litres: 2250,
    capacity_utilization_pct: 44.33,
  },
  collection_workflows: {
    route_key: 'route-live-1',
    total_assigned_bins: 10,
    collected_bins: 2,
    pending_collections: 7,
    in_progress_collections: 1,
    total_waste_litres: 997.47,
    collected_waste_litres: 198.5,
    completion_percentage: 20,
    vehicle_capacity_utilization_pct: 44.33,
    vehicles: { total: 3, pending: 2, in_progress: 1, collected: 0 },
  },
}

beforeEach(() => {
  vi.clearAllMocks()
  api.getStatistics.mockResolvedValue({ data: initialStats })
  api.getBins.mockResolvedValue({
    data: [
      { id: 'BIN_01', current_fill: 85.0, priority: 'CRITICAL' },
      { id: 'BIN_02', current_fill: 68.0, priority: 'WARNING' },
    ],
  })
  api.getRoutes.mockResolvedValue({
    data: {
      status: 'available',
      route_key: 'route-live-1',
      summary: { vehicles_used: 3, assigned_bins: 10 },
    },
  })
  api.getReadings.mockResolvedValue({
    data: [
      {
        id: 1,
        bin_id: 'BIN_01',
        fill_level: 85.0,
        recorded_at: '2026-12-27T10:00:00Z',
      },
    ],
  })
})

test('loads live statistics, bins, and routes on dashboard', async () => {
  render(<Dashboard />)

  expect(await screen.findByText('30')).toBeTruthy()
  expect(screen.getByText('49.82%')).toBeTruthy()
  expect(screen.getByText('20%')).toBeTruthy()
  expect(screen.getByText('44.33%')).toBeTruthy()
  expect(screen.getByText('Active route: route-live-1')).toBeTruthy()
  expect(api.getStatistics).toHaveBeenCalledTimes(1)
  expect(api.getBins).toHaveBeenCalledTimes(1)
  expect(api.getRoutes).toHaveBeenCalledTimes(1)
})

test('refreshes dashboard statistics when collection-status-updated event fires', async () => {
  render(<Dashboard />)
  expect(await screen.findByText('20%')).toBeTruthy()

  api.getStatistics.mockResolvedValueOnce({
    data: {
      ...initialStats,
      collection_workflows: {
        ...initialStats.collection_workflows,
        collected_bins: 5,
        completion_percentage: 50,
      },
    },
  })

  act(() => {
    window.dispatchEvent(new CustomEvent('collection-status-updated'))
  })

  await waitFor(() => expect(api.getStatistics).toHaveBeenCalledTimes(2))
  expect(await screen.findByText('50%')).toBeTruthy()
})

test('shows error state when dashboard API request fails', async () => {
  api.getStatistics.mockRejectedValueOnce({
    response: { data: { error: 'Database is not configured.' } },
  })
  render(<Dashboard />)

  expect(await screen.findByText('Unable to load data')).toBeTruthy()
  expect(screen.getByText('Database is not configured.')).toBeTruthy()
})
