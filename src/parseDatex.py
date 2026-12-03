import hashlib
import json
import sqlite3
import time
import xml.etree.ElementTree as et
import os.path as osp
from datetime import datetime as dt
from pathlib import Path
import gzip
import warnings

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
import requests
from urllib3.exceptions import InsecureRequestWarning

warnings.simplefilter('ignore', InsecureRequestWarning)

projRootPath = Path(__file__).resolve().parent.parent

def noneToStrNull(s):
    if s is None:
        return "Null"
    else:
        return s

def logError(data, chargerId, error):
    errorLog = {
        'ChargerId': chargerId,
        'Error': error,
        'LoggedDate': dt.today().strftime('%Y-%m-%d')
    }
    data['errors'].append(errorLog)

def element_text(elem):
    if elem is None or elem.text is None:
        return None
    text = elem.text.strip()
    return text if text else None

def normalize_refill_point_id(external_id, raw_id):
    if external_id is not None:
        ext = str(external_id).strip()
        if ext:
            return ext
    if raw_id is None:
        return None
    raw = str(raw_id).strip()
    if not raw:
        return None
    # Preserve IDs that already use '*' (e.g. FI*911*<uuid>) instead of rewriting hyphens
    if '*' not in raw and '-' in raw:
        return raw.replace('-', '*')
    return raw

def parse_max_power_watts(value_text):
    if value_text is None:
        return None
    try:
        return int(round(float(value_text)))
    except (ValueError, TypeError):
        return None

def make_plug_id(refill_point_id, connector_index):
    if connector_index <= 1:
        return refill_point_id
    return f'{refill_point_id}#{connector_index}'

def extract_city(site, ns):
    city = element_text(site.find('.//ns2:city/ns:values/ns:value', ns))
    if city is not None:
        return city

    # ES-style DATEX: municipality embedded in addressLine text
    for address_line in site.findall('.//ns2:addressLine', ns):
        for value in address_line.findall('.//ns:value', ns):
            text = element_text(value)
            if text is None:
                continue
            prefix = 'Municipio:'
            if text.startswith(prefix):
                city = text[len(prefix):].strip()
                if city:
                    return city
    return None

# Connect to SQLite DB and return connection
def connect_db(db_name):
    dbpath = osp.normpath(f'{projRootPath}/data/{db_name}')
    conn = sqlite3.connect(dbpath)
    conn.execute('pragma foreign_keys = ON')
    return conn

def load_countries(conn):
    rows = conn.execute('''
        select CountryIso, CountryName, DatexFormat, SourceUrl, LastDataHash, LastUpdateDate
        from Countries
        order by CountryIso
    ''').fetchall()
    return [
        {
            'CountryIso': r[0],
            'CountryName': r[1],
            'DatexFormat': r[2],
            'SourceUrl': r[3],
            'LastDataHash': r[4],
            'LastUpdateDate': r[5],
        }
        for r in rows
    ]

def static_source_name(country_iso, datex_format):
    ext = 'json' if datex_format.upper() == 'JSON' else 'xml'
    return f'{country_iso}_NAP_Static.{ext}'

def download_static(url, attempts=3, base_delay_seconds=2):
    headers = {}
    if 'digitraffic.fi' in url:
        headers['Digitraffic-User'] = 'emobility-repo/parseDatex'

    last_error = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(url, headers=headers, timeout=300, verify=False)
            response.raise_for_status()
            return response.content
        except Exception as error:
            last_error = error
            if attempt >= attempts:
                break
            delay = base_delay_seconds * (2 ** (attempt - 1))
            print(
                f'download attempt {attempt}/{attempts} failed: {error}; '
                f'retrying in {delay}s'
            )
            time.sleep(delay)

    raise last_error

def content_hash(content):
    return hashlib.sha256(content).hexdigest()

def save_static_gz(source_name, content):
    filepath = osp.normpath(f'{projRootPath}/data/sources/{source_name}.gz')
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(filepath, 'wb') as f:
        f.write(content)
    return filepath

def update_country_ingest_meta(conn, country_iso, data_hash):
    conn.execute(
        '''
        update Countries
        set LastDataHash = ?, LastUpdateDate = ?
        where CountryIso = ?
        ''',
        (data_hash, dt.today().strftime('%Y-%m-%d'), country_iso)
    )
    conn.commit()

# Decompress gz file and obtain the Datex II content into memory
def decompress_datex(xml_file):
    filepath = osp.normpath(f'{projRootPath}/data/sources/{xml_file}.gz')
    with gzip.open(filepath, "rt", encoding="utf-8") as f:
        file_content_str = f.read()
    return file_content_str

def output_csv_path(country, filename):
    return osp.normpath(f'{projRootPath}/data/outputs/{country}_{filename}.csv')

def generate_charts(conn, country):
    data = pd.read_sql_query('''
    with recursive
        dates(InsertedDate) as (
            values(date('now', '-29 days'))
            union all
            select date(InsertedDate, '+1 day')
            from dates
            where InsertedDate < date('now')
        ),
        lastDates as (
            select InsertedDate, '0' as Qnt
            from dates
        ),
        chargersCount as (
            select c.InsertedDate, Count(c.ChargerId) as Qnt
            from Chargers c
            where c.CountryIso = :country
                and c.InsertedDate >= date('now', '-29 days')
            group by c.InsertedDate
        ),
        dataUnion as (
            select *
            from lastDates
            union
            select *
            from chargersCount
        )
    select InsertedDate, sum(Qnt) Qnt
    from dataUnion
    group by InsertedDate
    order by InsertedDate;
    ''', conn, params={'country': country})

    plt.style.use('dark_background')
    fig, ax = plt.subplots()
    fig.autofmt_xdate(rotation=90)

    bars = ax.bar(
        x=np.arange(len(data)),
        height=data['Qnt'],
        tick_label=data['InsertedDate'],
        color='cornflowerblue'
    )

    for bar in bars:
        height = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, height, f'{height}', ha='center', va='bottom', fontsize=7)

    average_y = np.mean(data['Qnt'])
    plt.axhline(y=average_y, color='r', linestyle='--', label=f'Average Y: {average_y:.1f}')
    ax.set_title(f'{country} — Deployed chargers in the last 30 days', color='white')
    ax.set_xlabel('Date', color='white')
    ax.set_ylabel('Number of deployed chargers', color='white')
    ax.grid(True, color='gray', linestyle='--', alpha=0.5)
    ax.xaxis.grid(False)
    plt.xticks(fontsize=7, ha='center')
    plt.legend()

    filepath = osp.normpath(f'{projRootPath}/data/outputs/{country}_Last30DayDeployedChargers.png')
    plt.savefig(filepath, dpi=300, bbox_inches='tight')
    plt.close(fig)

# Parse Datex II in memory and return data structure with Chargers and Plugs
def parse_datex(datexInMemory, default_country):
    root = et.fromstring(datexInMemory)

    ns = {
        'ns' : 'http://datex2.eu/schema/3/common',
        'ns2': 'http://datex2.eu/schema/3/locationExtension',
        'ns3': 'http://datex2.eu/schema/3/locationReferencing',
        'ns4': 'http://datex2.eu/schema/3/facilities',
        'ns5': 'http://datex2.eu/schema/3/commonExtension',
        'ns6': 'http://datex2.eu/schema/3/energyInfrastructure',
        'ns7': 'http://datex2.eu/schema/3/d2Payload',
        'xsi': 'http://www.w3.org/2001/XMLSchema-instance'
    }

    data = {
        'operators': [],
        'chargers': [],
        'refill_points': [],
        'plugs': [],
        'errors': []
    }

    insertedDate = dt.today().strftime('%Y-%m-%d')

    for site in root.findall('.//ns6:energyInfrastructureSite', ns):
        site_id = site.get('id')
        if site_id.count('-') >= 2:
            site_id = site_id.split('-', 1)[1] # Splits by dash, only once and gets the 2nd array value of the split. The first index of the array is 0.

        # Charger Location
        city = noneToStrNull(extract_city(site, ns))
        if city == "Null":
            logError(data, site_id, 'City is missing')

        country = element_text(site.find('.//ns2:countryCode', ns))
        if country is None:
            logError(data, site_id, 'Country is missing')
            country = default_country

        latitude = float(site.find('.//ns3:latitude', ns).text.strip())
        longitude = float(site.find('.//ns3:longitude', ns).text.strip())

        # Operator
        operator_elem = site.find('.//ns4:operator', ns)
        operator_abb = None

        # Prefer fac:operator id (e.g. ES*CEP -> CEP)
        if operator_elem is not None:
            op_id = operator_elem.get('id')
            if op_id and '*' in op_id:
                operator_abb = op_id.split('*', 1)[1][:3]

        if operator_abb is None:
            operator_abb_elem = site.find('.//ns6:refillPoint/ns4:externalIdentifier', ns)
            if operator_abb_elem is not None and operator_abb_elem.text and '*' in operator_abb_elem.text:
                operator_abb = operator_abb_elem.text.split('*')[1][:3]
            else:
                # The refillPoint ID might have either an asterisk (*) as separator or a hyphen (-)
                refill = site.find('.//ns6:refillPoint', ns)
                refillId = refill.get('id').strip() if refill is not None and refill.get('id') else ''
                if '-' in refillId:
                    operator_abb = refillId.split('-')[1][:3]
                elif '*' in refillId:
                    operator_abb = refillId.split('*')[1][:3]

        if operator_abb is None:
            logError(data, site_id, 'Operator abbreviation is missing')
            operator_abb = 'Null'

        if operator_elem is not None:
            other_abb = element_text(operator_elem.find('.//ns4:nationalOrganisationNumber', ns))
            operator_name = element_text(operator_elem.find('.//ns4:name/ns:values/ns:value', ns))
            tin = element_text(operator_elem.find('.//ns4:vatIdentificationNumber', ns))
            phone = element_text(operator_elem.find('.//ns4:telephoneNumber', ns))

            operator = {
                'OperatorAbb': operator_abb,
                'OperatorOtherAbb': other_abb if other_abb is not None else '',
                'OperatorName': operator_name if operator_name is not None else '',
                'CountryIso': country,
                'Tin': tin.replace(' ', '') if tin is not None else '',
                'Phone': phone.replace(' ', '') if phone is not None else ''
            }

            data['operators'].append(operator)
        else:
            logError(data, site_id, 'OPC is missing')

        # Charger Block
        charger = {
            'ChargerId': site_id,
            'CountryIso': country,
            'OperatorAbb': operator_abb,
            'City': city,
            'InsertedDate': insertedDate,
            'Lat': latitude,
            'Lon': longitude
        }

        charger['Data'] = f'{charger['ChargerId']}{charger['CountryIso']}{charger['OperatorAbb']}{charger['City']}{charger['Lat']}{charger['Lon']}'

        data['chargers'].append(charger)


        # RefillPoints & Connectors / Plugs
        for refill_point in site.findall('.//ns6:refillPoint', ns):
            external_id = element_text(refill_point.find('./ns4:externalIdentifier', ns))
            if external_id is None:
                external_id = element_text(refill_point.find('.//ns4:externalIdentifier', ns))
            refill_id = refill_point.get('id').strip() if refill_point.get('id') else None
            refill_point_id = normalize_refill_point_id(external_id, refill_id)
            if refill_point_id is None:
                logError(data, site_id, 'RefillPoint id is missing')
                continue

            max_delivery_text = element_text(refill_point.find('./ns6:maximumDeliveryAmount', ns))
            if max_delivery_text is None:
                max_delivery_text = element_text(refill_point.find('.//ns6:maximumDeliveryAmount', ns))
            rp_max_power = parse_max_power_watts(max_delivery_text)
            if max_delivery_text is not None and rp_max_power is None:
                logError(data, site_id, f'Invalid maximumDeliveryAmount on RefillPoint {refill_id or refill_point_id}')

            data['refill_points'].append({
                'RefillPointId': refill_point_id,
                'ChargerId': site_id,
                'MaxPower': rp_max_power
            })

            connectors = refill_point.findall('./ns6:connector', ns)
            if not connectors:
                connectors = refill_point.findall('.//ns6:connector', ns)
            if not connectors:
                logError(data, site_id, f'Connector is missing on RefillPoint {refill_id}')
                continue

            for conn_idx, connector in enumerate(connectors, start=1):
                plug_id = make_plug_id(refill_point_id, conn_idx)
                plug_design = element_text(connector.find('.//ns6:connectorType', ns))
                if plug_design is None:
                    logError(data, site_id, f'ConnectorType is missing on Plug {plug_id}')
                    continue

                voltage_text = element_text(connector.find('.//ns6:voltage', ns))
                current_text = element_text(connector.find('.//ns6:maximumCurrent', ns))
                max_power_text = element_text(connector.find('.//ns6:maxPowerAtSocket', ns))

                # Defaults match db_schema.sql when ES (or others) omit electrical fields; a reported 0 is stored as-is but logged, since MaxPower depends on Voltage and Current (400V vs 800V cars)
                if voltage_text is None:
                    logError(data, site_id, f'Voltage is missing on Plug {plug_id}')
                    voltage = 400
                else:
                    voltage = int(float(voltage_text))
                    if voltage == 0:
                        logError(data, site_id, f'Voltage is 0 on Plug {plug_id}')

                if current_text is None:
                    logError(data, site_id, f'Current is missing on Plug {plug_id}')
                    current = 16
                else:
                    current = int(float(current_text))
                    if current == 0:
                        logError(data, site_id, f'Current is 0 on Plug {plug_id}')

                if max_power_text is None:
                    logError(data, site_id, f'MaxPower is missing on Plug {plug_id}')
                    max_power = 11000
                else:
                    max_power = int(float(max_power_text))

                plug = {
                    'PlugId': plug_id,
                    'ChargerId': site_id,
                    'RefillPointId': refill_point_id,
                    'PlugDesign': plug_design,
                    'Voltage': voltage,
                    'Current': current,
                    'MaxPower': max_power
                }

                data['plugs'].append(plug)

    data['operators'].sort(key=lambda r: (r['CountryIso'], r['OperatorAbb']))
    data['chargers'].sort(key=lambda r: r['ChargerId'])
    data['refill_points'].sort(key=lambda r: (r['ChargerId'], r['RefillPointId']))
    data['plugs'].sort(key=lambda r: (r['ChargerId'], r['PlugId']))
    data['errors'].sort(key=lambda r: (r['ChargerId'], r['Error']))

    return data


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]

def json_text(value):
    # DATEX II JSON multilingual string: {"values": [{"lang": "fi", "value": "..."}]}
    if isinstance(value, dict):
        for item in as_list(value.get('values')):
            text = json_text(item.get('value') if isinstance(item, dict) else item)
            if text is not None:
                return text
        if 'value' in value:
            return json_text(value['value'])
        return None
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None

def json_extract_city(site):
    address = (site.get('locationReference') or {}).get('locxFacilityLocation', {}).get('address') or {}
    city = json_text(address.get('city'))
    if city is not None:
        return city

    # ES-style: municipality embedded in addressLine text
    prefix = 'Municipio:'
    for address_line in as_list(address.get('addressLine')):
        text = json_text(address_line.get('text')) if isinstance(address_line, dict) else None
        if text is not None and text.startswith(prefix):
            city = text[len(prefix):].strip()
            if city:
                return city
    return None

def json_extract_coordinates(site):
    candidates = [(site.get('locationReference') or {})] + [
        e for e in as_list(site.get('entrance')) if isinstance(e, dict)
    ]
    for candidate in candidates:
        coords = (
            (candidate.get('locPointLocation') or {})
            .get('pointByCoordinates', {})
            .get('pointCoordinates')
        )
        if coords and coords.get('latitude') is not None and coords.get('longitude') is not None:
            return float(coords['latitude']), float(coords['longitude'])
    return None, None

def json_operator_abb_from_org_id(org_id):
    # FI style ORG*FI*911*hash -> 911; ES style ES*CEP -> CEP
    if not org_id or '*' not in org_id:
        return None
    parts = org_id.split('*')
    if parts[0] == 'ORG' and len(parts) >= 3:
        return parts[2][:3]
    return org_id.split('*', 1)[1][:3]

# Parse Datex II JSON in memory; same data structure as parse_datex
def parse_datex_json(datexInMemory, default_country):
    root = json.loads(datexInMemory)

    data = {
        'operators': [],
        'chargers': [],
        'refill_points': [],
        'plugs': [],
        'errors': []
    }

    insertedDate = dt.today().strftime('%Y-%m-%d')

    sites = []
    for payload in as_list(root.get('payload')):
        publication = payload.get('egiEnergyInfrastructureTablePublication') or {}
        for table in as_list(publication.get('energyInfrastructureTable')):
            sites.extend(as_list(table.get('energyInfrastructureSite')))

    seen_site_ids = set()

    for site in sites:
        site_id = site.get('idG')
        if not site_id:
            print('JSON site without idG skipped')
            continue
        # The XML rule (strip text before the first dash) would reduce FI ids like
        # FI*911*<uuid> to the UUID tail, so it only applies to non '*' ids.
        if '*' not in site_id and site_id.count('-') >= 2:
            site_id = site_id.split('-', 1)[1]

        if site_id in seen_site_ids:
            logError(data, site_id, 'Duplicate site id in source')
            continue
        seen_site_ids.add(site_id)

        # Charger Location
        city = noneToStrNull(json_extract_city(site))
        if city == "Null":
            logError(data, site_id, 'City is missing')

        address = (site.get('locationReference') or {}).get('locxFacilityLocation', {}).get('address') or {}
        country = json_text(address.get('countryCode'))
        if country is None:
            logError(data, site_id, 'Country is missing')
            country = default_country

        latitude, longitude = json_extract_coordinates(site)
        if latitude is None or longitude is None:
            # Chargers.Lat/Lon are not null; XML parser would abort here
            logError(data, site_id, 'Coordinates are missing')
            continue

        stations = as_list(site.get('energyInfrastructureStation'))
        refill_points = []
        for station in stations:
            for refill_point in as_list(station.get('refillPoint')):
                refill_points.append(refill_point.get('egiElectricChargingPoint', refill_point))

        # Operator
        operator_elem = (site.get('operator') or {}).get('facOrganisationSpecification')
        operator_abb = None

        if operator_elem is not None:
            operator_abb = json_operator_abb_from_org_id(operator_elem.get('idG'))

        if operator_abb is None:
            external_id = json_text(refill_points[0].get('externalIdentifier')) if refill_points else None
            if external_id and '*' in external_id:
                operator_abb = external_id.split('*')[1][:3]
            else:
                refill_id = (json_text(refill_points[0].get('idG')) or '') if refill_points else ''
                if '-' in refill_id:
                    operator_abb = refill_id.split('-')[1][:3]
                elif '*' in refill_id:
                    operator_abb = refill_id.split('*')[1][:3]

        if operator_abb is None:
            logError(data, site_id, 'Operator abbreviation is missing')
            operator_abb = 'Null'

        if operator_elem is not None:
            other_abb = json_text(operator_elem.get('nationalOrganisationNumber'))
            operator_name = json_text(operator_elem.get('name'))
            tin = json_text(operator_elem.get('vatIdentificationNumber'))
            phone = json_text(operator_elem.get('telephoneNumber'))

            operator = {
                'OperatorAbb': operator_abb,
                'OperatorOtherAbb': other_abb if other_abb is not None else '',
                'OperatorName': operator_name if operator_name is not None else '',
                'CountryIso': country,
                'Tin': tin.replace(' ', '') if tin is not None else '',
                'Phone': phone.replace(' ', '') if phone is not None else ''
            }

            data['operators'].append(operator)
        else:
            logError(data, site_id, 'OPC is missing')

        # Charger Block
        charger = {
            'ChargerId': site_id,
            'CountryIso': country,
            'OperatorAbb': operator_abb,
            'City': city,
            'InsertedDate': insertedDate,
            'Lat': latitude,
            'Lon': longitude
        }

        charger['Data'] = f'{charger['ChargerId']}{charger['CountryIso']}{charger['OperatorAbb']}{charger['City']}{charger['Lat']}{charger['Lon']}'

        data['chargers'].append(charger)

        # RefillPoints & Connectors / Plugs
        for refill_point in refill_points:
            refill_id = json_text(refill_point.get('idG'))
            external_id = json_text(refill_point.get('externalIdentifier'))
            refill_point_id = normalize_refill_point_id(external_id, refill_id)
            if refill_point_id is None:
                logError(data, site_id, 'RefillPoint id is missing')
                continue

            max_delivery_text = json_text(refill_point.get('maximumDeliveryAmount'))
            rp_max_power = parse_max_power_watts(max_delivery_text)
            if max_delivery_text is not None and rp_max_power is None:
                logError(data, site_id, f'Invalid maximumDeliveryAmount on RefillPoint {refill_id or refill_point_id}')

            data['refill_points'].append({
                'RefillPointId': refill_point_id,
                'ChargerId': site_id,
                'MaxPower': rp_max_power
            })

            connectors = as_list(refill_point.get('connector'))
            if not connectors:
                logError(data, site_id, f'Connector is missing on RefillPoint {refill_id}')
                continue

            for conn_idx, connector in enumerate(connectors, start=1):
                if not isinstance(connector, dict):
                    logError(data, site_id, f'Connector is missing on RefillPoint {refill_id}')
                    continue

                plug_id = make_plug_id(refill_point_id, conn_idx)
                plug_design = json_text(connector.get('connectorType'))
                if plug_design is None:
                    logError(data, site_id, f'ConnectorType is missing on Plug {plug_id}')
                    continue

                voltage_text = json_text(connector.get('voltage'))
                current_text = json_text(connector.get('maximumCurrent'))
                max_power_text = json_text(connector.get('maxPowerAtSocket'))

                # Defaults match db_schema.sql when a publisher omits electrical fields; a reported 0 is stored as-is but logged, since MaxPower depends on Voltage and Current (400V vs 800V cars)
                if voltage_text is None:
                    logError(data, site_id, f'Voltage is missing on Plug {plug_id}')
                    voltage = 400
                else:
                    voltage = int(float(voltage_text))
                    if voltage == 0:
                        logError(data, site_id, f'Voltage is 0 on Plug {plug_id}')

                if current_text is None:
                    logError(data, site_id, f'Current is missing on Plug {plug_id}')
                    current = 16
                else:
                    current = int(float(current_text))
                    if current == 0:
                        logError(data, site_id, f'Current is 0 on Plug {plug_id}')

                if max_power_text is None:
                    logError(data, site_id, f'MaxPower is missing on Plug {plug_id}')
                    max_power = 11000
                else:
                    max_power = int(float(max_power_text))

                data['plugs'].append({
                    'PlugId': plug_id,
                    'ChargerId': site_id,
                    'RefillPointId': refill_point_id,
                    'PlugDesign': plug_design,
                    'Voltage': voltage,
                    'Current': current,
                    'MaxPower': max_power
                })

    data['operators'].sort(key=lambda r: (r['CountryIso'], r['OperatorAbb']))
    data['chargers'].sort(key=lambda r: r['ChargerId'])
    data['refill_points'].sort(key=lambda r: (r['ChargerId'], r['RefillPointId']))
    data['plugs'].sort(key=lambda r: (r['ChargerId'], r['PlugId']))
    data['errors'].sort(key=lambda r: (r['ChargerId'], r['Error']))

    return data

def enforce_unique_ids(data):
    # RefillPointId and PlugId are global PKs: keep the first occurrence and flag RefillPoints reused by another charger
    owners = {}
    kept_refill_points = []
    dropped_refill_points = set()
    for refill_point in data['refill_points']:
        refill_id = refill_point['RefillPointId']
        owner = owners.get(refill_id)
        if owner is None:
            owners[refill_id] = refill_point['ChargerId']
            kept_refill_points.append(refill_point)
        elif owner == refill_point['ChargerId']:
            next(rp for rp in kept_refill_points if rp['RefillPointId'] == refill_id)['MaxPower'] = refill_point['MaxPower']
        else:
            dropped_refill_points.add((refill_id, refill_point['ChargerId']))
            logError(data, refill_point['ChargerId'], f'RefillPoint {refill_id} is already used by charger {owner}')
    data['refill_points'] = kept_refill_points

    seen_plugs = set()
    kept_plugs = []
    for plug in data['plugs']:
        if (plug['RefillPointId'], plug['ChargerId']) in dropped_refill_points or plug['PlugId'] in seen_plugs:
            continue
        seen_plugs.add(plug['PlugId'])
        kept_plugs.append(plug)
    data['plugs'] = kept_plugs
    data['errors'].sort(key=lambda r: (r['ChargerId'], r['Error']))
    return data

def parse_static(content, datex_format, country):
    text = content.decode('utf-8-sig')
    fmt = datex_format.upper()
    if fmt == 'XML':
        return enforce_unique_ids(parse_datex(text, country))
    if fmt == 'JSON':
        return enforce_unique_ids(parse_datex_json(text, country))
    raise ValueError(f'Unsupported DatexFormat {datex_format}')


# Insert operators
def insert_operators(conn, data):
    cursor = conn.cursor()

    for operator in data['operators']:
        cursor.execute('''
            insert or ignore into Operators (OperatorAbb, OperatorOtherAbb, OperatorName, CountryIso, Tin, Phone)
            values (?, ?, ?, ?, ?, ?);
        ''', (
            operator['OperatorAbb'],
            operator['OperatorOtherAbb'],
            operator['OperatorName'],
            operator['CountryIso'],
            operator['Tin'],
            operator['Phone']
        ))

    conn.commit()

def insert_errors(conn, data, country):
    cursor = conn.cursor()

    cursor.execute('drop table if exists TempParseErrors')
    cursor.execute('''
        create temp table TempParseErrors (
            ChargerId varchar(64) not null,
            Error varchar(250) not null,
            primary key (ChargerId, Error)
        );
    ''')

    for error in data['errors']:
        cursor.execute('''
            insert or ignore into TempParseErrors (ChargerId, Error)
            values (?, ?);
        ''', (
            error['ChargerId'],
            error['Error']
        ))
        cursor.execute('''
            insert or ignore into ParseErrors (ChargerId, Error, LoggedDate)
            values (?, ?, ?);
        ''', (
            error['ChargerId'],
            error['Error'],
            error['LoggedDate']
        ))

    # Prune resolved errors for this country only; still-active rows keep their original LoggedDate
    cursor.execute('''
        delete from ParseErrors
        where ChargerId in (
            select ChargerId
            from Chargers
            where CountryIso = ?
        )
        and not exists (
            select 1
            from TempParseErrors t
            where t.ChargerId = ParseErrors.ChargerId
              and t.Error = ParseErrors.Error
        );
    ''', (country,))

    conn.commit()
    cursor.execute('drop table TempParseErrors')

# Insert temp chargers (only IDs)
def tmp_chargers_deltas(conn, data, country, commit=True):
    cursor = conn.cursor()

    cursor.execute('drop table if exists TempChargers')
    cursor.execute('''
        create temp table TempChargers (
            ChargerId varchar(64) primary key
        );
    ''')

    for charger in data['chargers']:
        cursor.execute('''
            insert into TempChargers (ChargerId)
            values (?);
        ''', (charger['ChargerId'],))

    # Output Removed Delta
    query = pd.read_sql_query('''
        select c.ChargerId,
            c.OperatorAbb,
            o.OperatorName,
            c.City,
            c.Lat,
            c.Lon
        from Chargers c
        join Operators o on o.OperatorAbb = c.OperatorAbb
            and o.CountryIso = c.CountryIso
        where c.CountryIso = :country
            and c.Active = 'Yay'
            and c.ChargerId not in (
                select ChargerId
                from TempChargers
            );
    ''', conn, params={'country': country})
    query.to_csv(output_csv_path(country, 'Chargers_Today_Removed'), sep=",", index=None, mode="w")

    cursor.execute('''
        update Chargers
        set Active = 'Nay'
        where CountryIso = ?
            and ChargerId not in (
                select ChargerId
                from TempChargers
            );
    ''', (country,))

    # Output Readded Delta
    query = pd.read_sql_query('''
        select c.ChargerId,
            c.OperatorAbb,
            o.OperatorName,
            c.City,
            c.Lat,
            c.Lon
        from Chargers c
        join Operators o on o.OperatorAbb = c.OperatorAbb
            and o.CountryIso = c.CountryIso
        where c.CountryIso = :country
            and c.Active = 'Nay'
            and c.ChargerId in (
                select ChargerId
                from TempChargers
            );
    ''', conn, params={'country': country})
    query.to_csv(output_csv_path(country, 'Chargers_Today_Readded'), sep=",", index=None, mode="w")

    cursor.execute('''
        update Chargers
        set Active = 'Yay'
        where CountryIso = ?
            and ChargerId in (
                select ChargerId
                from TempChargers
            );
    ''', (country,))

    # Delete child Plugs via RefillPoints before parent RefillPoints to satisfy FK constraint
    cursor.execute('''
        delete from Plugs
        where RefillPointId in (
            select rp.RefillPointId
            from RefillPoints rp
            where rp.ChargerId in (select ChargerId from TempChargers)
        );
    ''')

    cursor.execute('''
        delete from RefillPoints
        where ChargerId in (select ChargerId from TempChargers);
    ''')

    cursor.execute('drop table TempChargers')

    if commit:
        conn.commit()

# Insert or update chargers
def insert_or_update_chargers(conn, data):
    cursor = conn.cursor()

    for charger in data['chargers']:
        chargerId = charger['ChargerId']
        cursor.execute('select concat(ChargerId, CountryIso, OperatorAbb, City, Lat, Lon) from Chargers where ChargerId = ?;', (chargerId,))
        row = cursor.fetchone()
        if(row is None):
            cursor.execute('''
                insert or ignore into Chargers (ChargerId, CountryIso, OperatorAbb, City, InsertedDate, Lat, Lon)
                values (?, ?, ?, ?, ?, ?, ?);
            ''', (
                charger['ChargerId'],
                charger['CountryIso'],
                charger['OperatorAbb'],
                charger['City'],
                charger['InsertedDate'],
                charger['Lat'],
                charger['Lon']
            ))

            conn.commit()
            continue

        else:
            existingChargerData = row[0]
            if(existingChargerData != charger['Data']):
                cursor.execute('''
                    update Chargers
                    set CountryIso = ?, OperatorAbb = ?, City = ?, Lat = ?, Lon = ?
                    where ChargerId = ?;
                ''', (
                    charger['CountryIso'],
                    charger['OperatorAbb'],
                    charger['City'],
                    charger['Lat'],
                    charger['Lon'],
                    charger['ChargerId']
                ))

                conn.commit()

# Insert refill points
def insert_refill_points(conn, data, commit=True):
    cursor = conn.cursor()

    for refill_point in data['refill_points']:
        # RefillPointId is the PK: the current feed supersedes any stale row (and its plugs) held by another charger
        cursor.execute('''
            delete from Plugs
            where RefillPointId in (
                select RefillPointId
                from RefillPoints
                where RefillPointId = ?
                    and ChargerId <> ?
            );
        ''', (
            refill_point['RefillPointId'],
            refill_point['ChargerId']
        ))
        cursor.execute('''
            delete from RefillPoints
            where RefillPointId = ?
                and ChargerId <> ?;
        ''', (
            refill_point['RefillPointId'],
            refill_point['ChargerId']
        ))
        cursor.execute('''
            insert into RefillPoints (RefillPointId, ChargerId, MaxPower)
            values (?, ?, ?)
            on conflict (RefillPointId) do update
            set ChargerId = excluded.ChargerId,
                MaxPower = excluded.MaxPower;
        ''', (
            refill_point['RefillPointId'],
            refill_point['ChargerId'],
            refill_point['MaxPower']
        ))

    if commit:
        conn.commit()

# Insert plugs
def insert_plugs(conn, data, commit=True):
    cursor = conn.cursor()

    for plug in data['plugs']:
        cursor.execute('''
            insert or ignore into Plugs (PlugId, RefillPointId, PlugDesign, Voltage, Current, MaxPower)
            values (?, ?, ?, ?, ?, ?);
        ''', (
            plug['PlugId'],
            plug['RefillPointId'],
            plug['PlugDesign'],
            plug['Voltage'],
            plug['Current'],
            plug['MaxPower']
        ))

    if commit:
        conn.commit()

# Generate CSVs
def generate_output_csvs(conn, country):
    params = {'country': country}

    query = pd.read_sql_query('''
        with
        countAllChargers as (
            select count(1) total
            from Chargers
            where CountryIso = :country
                and Active = 'Yay'
        ),
        cte1 as (
            select
                o.OperatorAbb 'Operator',
                o.OperatorName,
                count(c.OperatorAbb) as 'Qty'
            from Operators o
            join Chargers c on c.OperatorAbb = o.OperatorAbb
                and c.CountryIso = o.CountryIso
                and c.CountryIso = :country
                and c.Active = 'Yay'
            group by o.OperatorAbb, o.OperatorName
            order by Qty desc
        ),
        cte2 as (
            select
            row_number() over() 'Rank',
            cte1.*,
            cast(cte1.Qty as real) / cast(countAllChargers.total as real) 'MarketShare'
            from cte1, countAllChargers
        )
        select
        cte2.*,
        sum(MarketShare) over (order by Rank) 'CumulativeMarketShare'
        from cte2;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Market_Share_Analysis'), sep=",", index=None, mode="w")

    # PT-only: market share aggregating Galp OPCs
    if country == 'PT':
        query = pd.read_sql_query('''
            with
            countAllChargers as (
                select count(1) total
                from Chargers
                where CountryIso = :country
                    and Active = 'Yay'
            ),
            galpGroupData as (
                select
                    'GRG' as 'OperatorAbb',
                    'Grupo Galp (GLP+GLG+MLT)' as 'OperatorName',
                    count(c.ChargerId) as 'Qty'
                from Chargers c
                join Operators o on o.OperatorAbb = c.OperatorAbb
                    and o.CountryIso = c.CountryIso
                where c.OperatorAbb in ('GLP', 'GLG', 'MLT')
                    and c.CountryIso = :country
                    and c.Active = 'Yay'
            ),
            allDataExpectGalp as (
                select
                    o.OperatorAbb,
                    o.OperatorName,
                    count(c.OperatorAbb) as 'Qty'
                from Operators o
                join Chargers c on c.OperatorAbb = o.OperatorAbb
                    and c.CountryIso = o.CountryIso
                    and c.CountryIso = :country
                    and c.Active = 'Yay'
                where o.OperatorAbb not in ('GLP', 'GLG', 'MLT')
                group by o.OperatorAbb, o.OperatorName
            ),
            allData as (
                select OperatorAbb, OperatorName, Qty
                from galpGroupData
                union
                select OperatorAbb, OperatorName, Qty
                from allDataExpectGalp
                order by Qty desc
            ),
            cte2 as (
                select
                row_number() over() 'Rank',
                allData.*,
                cast(allData.Qty as real) / cast(countAllChargers.total as real) 'MarketShare'
                from allData, countAllChargers
            )
            select
            cte2.*,
            sum(MarketShare) over (order by Rank) 'CumulativeMarketShare'
            from cte2;
        ''', conn, params=params)
        query.to_csv(output_csv_path(country, 'Market_ShareAgg_Analysis'), sep=",", index=None, mode="w")

    # Output installed power per Operator as CSV (aggregated per RefillPoint to avoid double-counting shared bays)
    query = pd.read_sql_query('''
        with refillPointPower as (
            select
                rp.ChargerId,
                rp.RefillPointId,
                coalesce(rp.MaxPower, max(p.MaxPower)) as EffectivePower
            from RefillPoints rp
            left join Plugs p on p.RefillPointId = rp.RefillPointId
            group by rp.ChargerId, rp.RefillPointId
            having EffectivePower is not null
        )
        select o.OperatorAbb, o.OperatorName, sum(rpp.EffectivePower)/1000 'Total Power (kW)'
        from refillPointPower rpp
        join Chargers c on c.ChargerId = rpp.ChargerId
        join Operators o on o.OperatorAbb = c.OperatorAbb
            and o.CountryIso = c.CountryIso
        where c.CountryIso = :country
            and c.Active = 'Yay'
        group by o.OperatorAbb, o.OperatorName
        order by sum(rpp.EffectivePower) desc;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Market_PowerShare_Analysis'), sep=",", index=None, mode="w")

    # PT-only: installed power aggregating Galp OPCs
    if country == 'PT':
        query = pd.read_sql_query('''
            with
            refillPointPower as (
                select
                    rp.ChargerId,
                    rp.RefillPointId,
                    coalesce(rp.MaxPower, max(p.MaxPower)) as EffectivePower
                from RefillPoints rp
                left join Plugs p on p.RefillPointId = rp.RefillPointId
                group by rp.ChargerId, rp.RefillPointId
                having EffectivePower is not null
            ),
            galpGroupData as (
                select 'GRG' OperatorAbb, 'Grupo Galp (GLP+GLG+MLT)' OperatorName, sum(rpp.EffectivePower)/1000 total
                from refillPointPower rpp
                join Chargers c on c.ChargerId = rpp.ChargerId
                join Operators o on o.OperatorAbb = c.OperatorAbb
                    and o.CountryIso = c.CountryIso
                where o.OperatorAbb in ('GLP', 'GLG', 'MLT')
                    and c.CountryIso = :country
                    and c.Active = 'Yay'
            ),
            allDataExpectGalp as (
                select o.OperatorAbb, o.OperatorName, sum(rpp.EffectivePower)/1000 total
                from refillPointPower rpp
                join Chargers c on c.ChargerId = rpp.ChargerId
                join Operators o on o.OperatorAbb = c.OperatorAbb
                    and o.CountryIso = c.CountryIso
                where o.OperatorAbb not in ('GLP', 'GLG', 'MLT')
                    and c.CountryIso = :country
                    and c.Active = 'Yay'
                group by o.OperatorAbb, o.OperatorName
            )
            select OperatorAbb, OperatorName, total 'Total Power (kW)'
            from galpGroupData
            union
            select OperatorAbb, OperatorName, total 'Total Power (kW)'
            from allDataExpectGalp
            order by total desc;
        ''', conn, params=params)
        query.to_csv(output_csv_path(country, 'Market_PowerShareAgg_Analysis'), sep=",", index=None, mode="w")

    # Output Operators as CSV
    query = pd.read_sql_query('''
        select *
        from Operators
        where CountryIso = :country
        order by OperatorAbb;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Operators'), sep=",", index=None, mode="w")

    # Output Active Chargers as CSV
    query = pd.read_sql_query('''
        select ChargerId,
            OperatorAbb,
            City,
            InsertedDate,
            Lat,
            Lon
        from Chargers
        where CountryIso = :country and Active = 'Yay'
        order by ChargerId;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Chargers_Active'), sep=",", index=None, mode="w")

    # Output Inactive Chargers as CSV
    query = pd.read_sql_query('''
        select ChargerId,
            OperatorAbb,
            City,
            InsertedDate,
            Lat,
            Lon
        from Chargers
        where CountryIso = :country and Active = 'Nay'
        order by ChargerId;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Chargers_Inactive'), sep=",", index=None, mode="w")

    # Output Today's New Chargers as CSV
    query = pd.read_sql_query('''
        select c.ChargerId,
            c.OperatorAbb,
            o.OperatorName,
            c.City,
            c.Lat,
            c.Lon
        from Chargers c
        join Operators o on o.OperatorAbb = c.OperatorAbb
            and o.CountryIso = c.CountryIso
        where c.InsertedDate = date('now')
            and c.CountryIso = :country
        order by ChargerId;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Chargers_Today_New'), sep=",", index=None, mode="w")

    # Output Chargers per Municipality
    query = pd.read_sql_query('''
        select City, count(1) Qty
        from Chargers
        where CountryIso = :country
            and Active = 'Yay'
        group by City
        order by Qty desc, City asc;
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Chargers_Per_Municipality'), sep=",", index=None, mode="w")

    # PT-only: chargers per district (Concelhos/Distritos)
    if country == 'PT':
        query = pd.read_sql_query('''
            select d.Distrito, count(1) Qty
            from Chargers c
            join Concelhos cc on cc.Alias = c.City
            join Distritos d on d.Id = cc.Distrito
            where c.CountryIso = :country
                and Active = 'Yay'
            group by d.Id
            order by Qty desc, d.Distrito asc;
        ''', conn, params=params)
        query.to_csv(output_csv_path(country, 'Chargers_Per_District'), sep=",", index=None, mode="w")

    # Output Plugs Pt1
    query = pd.read_sql_query('''
        select c.ChargerId, p.PlugId, p.MaxPower
        from Plugs p
        join RefillPoints rp on rp.RefillPointId = p.RefillPointId
        join Chargers c on c.ChargerId = rp.ChargerId
        where c.CountryIso = :country
            and p.PlugDesign != 'chademo'
            and substr(c.ChargerId, 1, 1) <= 'L'
        order by c.ChargerId, p.PlugId
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Plugs_NonChademo_1'), sep=",", index=None, mode="w")

    # Output Plugs Pt2
    query = pd.read_sql_query('''
        select c.ChargerId, p.PlugId, p.MaxPower
        from Plugs p
        join RefillPoints rp on rp.RefillPointId = p.RefillPointId
        join Chargers c on c.ChargerId = rp.ChargerId
        where c.CountryIso = :country
            and p.PlugDesign != 'chademo'
            and substr(c.ChargerId, 1, 1) > 'L'
        order by c.ChargerId, p.PlugId
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Plugs_NonChademo_2'), sep=",", index=None, mode="w")

    # Output Errors for this country's chargers
    query = pd.read_sql_query('''
        select e.*
        from ParseErrors e
        join Chargers c on c.ChargerId = e.ChargerId
        where c.CountryIso = :country
        order by e.ChargerId, e.Error
    ''', conn, params=params)
    query.to_csv(output_csv_path(country, 'Errors'), sep=",", index=None, mode="w")


def main():
    db_name = 'data.db'
    conn = connect_db(db_name)
    any_change = False

    for country_row in load_countries(conn):
        country = country_row['CountryIso']
        datex_format = country_row['DatexFormat']
        source_url = country_row['SourceUrl']
        last_hash = country_row['LastDataHash']
        source_name = static_source_name(country, datex_format)

        try:
            print(f'{country}: downloading {source_url}')
            content = download_static(source_url)
            new_hash = content_hash(content)

            if last_hash is not None and new_hash == last_hash:
                print(f'{country}: unchanged ({new_hash[:12]}…), skip ingest')
            else:
                print(f'{country}: changed, updating Countries and ingesting')
                save_static_gz(source_name, content)

                data = parse_static(content, datex_format, country)
                insert_operators(conn, data)
                insert_or_update_chargers(conn, data)
                tmp_chargers_deltas(conn, data, country, commit=False)
                insert_refill_points(conn, data, commit=False)
                insert_plugs(conn, data, commit=True)
                insert_errors(conn, data, country)
                generate_output_csvs(conn, country)

                # Only remember the hash after a successful ingest, so a failed parse is retried next run
                update_country_ingest_meta(conn, country, new_hash)
                any_change = True

            generate_charts(conn, country)
        except Exception as error:
            conn.rollback()
            print(f'{country}: failed, continuing with next country — {error}')
            continue

    if any_change:
        conn.execute("VACUUM")
    conn.close()

if __name__ == "__main__":
    main()


