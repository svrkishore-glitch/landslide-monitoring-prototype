import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchModelStatus, fetchRegionalWeather } from './api.js'

test('fetchRegionalWeather falls back to Open-Meteo when /api/weather fails', async () => {
  const originalFetch = globalThis.fetch
  const calls = []

  globalThis.fetch = async (url) => {
    calls.push(String(url))
    if (String(url).startsWith('/api/weather')) {
      return { ok: false, status: 502 }
    }
    return {
      ok: true,
      status: 200,
      json: async () =>
        Array.from({ length: 8 }, () => ({
          timezone: 'Asia/Kolkata',
          current: { time: '2026-10-14T10:00', temperature_2m: 23, weather_code: 1 },
          hourly: {
            time: ['2026-10-14T10:00', '2026-10-14T11:00'],
            precipitation: [2.0, 3.5],
            precipitation_probability: [40, 80],
            soil_moisture_0_to_7cm: [0.3, 0.35],
          },
        })),
    }
  }

  try {
    const result = await fetchRegionalWeather()
    assert.equal(result.regions.length, 8)
    assert.equal(result.regions[0].next_24h_rain_mm, 5.5)
    assert.equal(result.regions[0].max_rain_probability, 80)
    assert.ok(calls.some((u) => u.includes('api.open-meteo.com')))
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('fetchModelStatus throws cleanly when backend is unavailable', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => ({ ok: false, status: 503 })
  try {
    await assert.rejects(() => fetchModelStatus(), /Model status request failed \(503\)/)
  } finally {
    globalThis.fetch = originalFetch
  }
})
