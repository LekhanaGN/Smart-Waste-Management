import { useEffect } from 'react'
import { MapContainer, Marker, Polyline, Popup, TileLayer, Tooltip, useMap } from 'react-leaflet'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import { getSimulatedVehicleLocation, SIMULATED_DEPOT } from '../utils/simulatedLocations'

const ROUTE_COLORS = ['#2563eb', '#ef8f24', '#7c3aed', '#0891b2', '#db2777']

function isValidCoord(value) {
  return value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value))
}

function markerIcon(color) {
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: `<span class="gis-marker" style="--marker-color:${color}"></span>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
    popupAnchor: [0, -12],
  })
}

function vehicleIcon(vehicleId) {
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: `<span class="gis-vehicle-marker" title="${vehicleId}">V</span>`,
    iconSize: [30, 30],
    iconAnchor: [15, 15],
    popupAnchor: [0, -15],
  })
}

function depotIcon() {
  return L.divIcon({
    className: 'gis-marker-wrapper',
    html: '<span class="gis-depot-marker" title="Simulated depot">D</span>',
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    popupAnchor: [0, -17],
  })
}

function FitMapBounds({ positions }) {
  const map = useMap()
  useEffect(() => {
    if (positions.length === 1) {
      map.setView(positions[0], 14)
      return
    }
    if (positions.length > 1) map.fitBounds(positions, { padding: [35, 35], maxZoom: 15 })
  }, [map, positions])
  return null
}

export default function GISMap({ bins = [], routes = [] }) {
  // Deduplicate bins by id and skip any rows missing real GPS coordinates
  const uniqueBinsMap = new Map()
  bins.forEach((bin) => {
    if (!bin?.id || uniqueBinsMap.has(bin.id)) return
    if (!isValidCoord(bin.latitude) || !isValidCoord(bin.longitude)) return
    uniqueBinsMap.set(bin.id, bin)
  })
  const validBins = Array.from(uniqueBinsMap.values())

  // Build quick lookup of stop assignment by bin_id
  const stopByBinId = new Map()
  routes.forEach((route) => {
    ;(route.stops || []).forEach((stop) => {
      if (stop?.bin_id && !stopByBinId.has(stop.bin_id)) {
        stopByBinId.set(stop.bin_id, {
          vehicleId: route.vehicle_id,
          vehicleName: route.vehicle_name || route.vehicle_id,
          vehicleStatus: String(route.vehicle_status || 'PENDING').toUpperCase(),
          stop,
        })
      }
    })
  })

  const binPositions = validBins.map((bin) => [Number(bin.latitude), Number(bin.longitude)])

  const routePositions = routes.flatMap((route) =>
    (route.stops || [])
      .filter((stop) => isValidCoord(stop?.latitude) && isValidCoord(stop?.longitude))
      .map((stop) => [Number(stop.latitude), Number(stop.longitude)]),
  )

  const vehiclePositions = routes.map((route) => {
    const location = getSimulatedVehicleLocation(route.vehicle_id)
    return [location.latitude, location.longitude]
  })
  const depotPosition = [SIMULATED_DEPOT.latitude, SIMULATED_DEPOT.longitude]
  const allPositions = [...binPositions, ...routePositions, ...vehiclePositions, depotPosition]
  const center = allPositions[0] || [12.9716, 77.5946]

  return (
    <article className="chart-card gis-card">
      <div className="card-heading">
        <div>
          <h2>GIS route map</h2>
          <p>Live bin locations and collection statuses with synthetic depot/vehicle starting points</p>
        </div>
        <div className="map-legend" aria-label="Map legend">
          <span><i className="legend-dot legend-normal" />Normal</span>
          <span><i className="legend-dot legend-warning" />Warning</span>
          <span><i className="legend-dot legend-critical" />Critical</span>
          <span><i className="legend-progress" />In Progress</span>
          <span><i className="legend-collected" />Collected</span>
          <span><i className="legend-vehicle">V</i>Vehicle</span>
          <span><i className="legend-depot">D</i>Simulated depot</span>
        </div>
      </div>

      <div className="gis-map-wrap">
        <MapContainer center={center} zoom={13} scrollWheelZoom className="gis-map" zoomControl>
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitMapBounds positions={allPositions} />

          <Marker position={depotPosition} icon={depotIcon()}>
            <Popup>
              <div className="map-popup">
                <strong>{SIMULATED_DEPOT.name}</strong>
                <span>{SIMULATED_DEPOT.id} · Synthetic</span>
                <dl>
                  <div><dt>Latitude</dt><dd>{SIMULATED_DEPOT.latitude}</dd></div>
                  <div><dt>Longitude</dt><dd>{SIMULATED_DEPOT.longitude}</dd></div>
                </dl>
              </div>
            </Popup>
            <Tooltip direction="top" offset={[0, -14]}>{SIMULATED_DEPOT.name}</Tooltip>
          </Marker>

          {validBins.map((bin) => {
            const lat = Number(bin.latitude)
            const lng = Number(bin.longitude)
            const priority = String(bin.priority || 'UNKNOWN').toUpperCase()
            const assigned = stopByBinId.get(bin.id)
            const collectionStatus = String(assigned?.stop?.collection_status || 'PENDING').toUpperCase()

            const color =
              assigned && collectionStatus === 'COLLECTED'
                ? '#64748b'
                : assigned && collectionStatus === 'IN_PROGRESS'
                  ? '#2563eb'
                  : priority === 'CRITICAL'
                    ? '#ef5b5b'
                    : priority === 'WARNING'
                      ? '#e8a52a'
                      : priority === 'NORMAL'
                        ? '#35a96f'
                        : '#8b9590'

            return (
              <Marker key={bin.id} position={[lat, lng]} icon={markerIcon(color)}>
                <Popup>
                  <div className="map-popup">
                    <strong>{bin.id}</strong>
                    <span>{bin.location_name || 'Location unavailable'}</span>
                    <dl>
                      <div><dt>Fill</dt><dd>{bin.current_fill == null ? '--' : `${bin.current_fill}%`}</dd></div>
                      <div><dt>Priority</dt><dd>{priority}</dd></div>
                      <div><dt>Waste</dt><dd>{bin.waste_volume_litres == null ? '--' : `${bin.waste_volume_litres} L`}</dd></div>
                      <div><dt>Capacity</dt><dd>{bin.capacity_litres == null ? '--' : `${bin.capacity_litres} L`}</dd></div>
                    </dl>
                    {assigned && (
                      <span>
                        Assigned: {assigned.vehicleId} (Stop #{assigned.stop.stop_number}) · {collectionStatus.replaceAll('_', ' ')}
                      </span>
                    )}
                  </div>
                </Popup>
                <Tooltip direction="top" offset={[0, -10]}>
                  {bin.id}{assigned ? ` · #${assigned.stop.stop_number} (${collectionStatus})` : ''}
                </Tooltip>
              </Marker>
            )
          })}

          {routes.map((route, routeIndex) => {
            const stops = (route.stops || [])
              .slice()
              .sort((a, b) => Number(a.stop_number || 0) - Number(b.stop_number || 0))
            const points = stops
              .filter((stop) => isValidCoord(stop?.latitude) && isValidCoord(stop?.longitude))
              .map((stop) => [Number(stop.latitude), Number(stop.longitude)])
            if (!points.length) return null
            const color = ROUTE_COLORS[routeIndex % ROUTE_COLORS.length]
            const vehicleLocation = getSimulatedVehicleLocation(route.vehicle_id)
            const routePoints = [[vehicleLocation.latitude, vehicleLocation.longitude], ...points]

            return (
              <Polyline
                key={`route-line-${route.vehicle_id || routeIndex}`}
                positions={routePoints}
                pathOptions={{
                  color,
                  weight: 4,
                  opacity: 0.82,
                  dashArray: routeIndex === 0 ? undefined : '8 5',
                }}
              >
                <Popup>
                  <div className="map-popup">
                    <strong>{route.vehicle_name || route.vehicle_id}</strong>
                    <span>
                      {points.length} stop{points.length === 1 ? '' : 's'} · {String(route.vehicle_status || 'PENDING').replaceAll('_', ' ')}
                    </span>
                  </div>
                </Popup>
              </Polyline>
            )
          })}

          {routes.map((route, routeIndex) => {
            const location = getSimulatedVehicleLocation(route.vehicle_id)
            const lat = Number(location.latitude)
            const lng = Number(location.longitude)
            return (
              <Marker
                key={`vehicle-${route.vehicle_id || routeIndex}`}
                position={[lat, lng]}
                icon={vehicleIcon(route.vehicle_id)}
              >
                <Popup>
                  <div className="map-popup">
                    <strong>Simulated {route.vehicle_name || route.vehicle_id}</strong>
                    <span>{route.vehicle_id} · Synthetic start · {String(route.vehicle_status || 'PENDING').replaceAll('_', ' ')}</span>
                    <dl>
                      <div><dt>Load</dt><dd>{route.total_load_litres ?? '--'} L</dd></div>
                      <div><dt>Utilization</dt><dd>{route.capacity_utilization_pct ?? '--'}%</dd></div>
                    </dl>
                  </div>
                </Popup>
                <Tooltip direction="top" offset={[0, -14]}>
                  Simulated {route.vehicle_name || route.vehicle_id} ({String(route.vehicle_status || 'PENDING').replaceAll('_', ' ')})
                </Tooltip>
              </Marker>
            )
          })}
        </MapContainer>
      </div>
    </article>
  )
}
