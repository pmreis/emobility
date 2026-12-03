-- delete from Plugs;
-- delete from Chargers;
-- delete from sqlite_sequence;


select distinct PlugDesign
from Plugs;


select *
from Plugs
where PlugDesign = 'iec60309x2single16';


select *
from Chargers
where length(ChargerId) > 9;


select PlugId, count(1) qnt
from Plugs
group by PlugId
order by qnt desc;


select *
from Plugs
where PlugId in (
    'PT*ATL*EAMD*00095*1',
    'PT*ATL*EAMD*00095*2',
    'PT*ATL*EAMD*00095*3',
    'PT*ATL*ENZR*00035*1',
    'PT*ATL*ENZR*00035*2'
)


select c.ChargerId, count(p.PlugId) plugCount
from Chargers c
left join RefillPoints rp on rp.ChargerId = c.ChargerId
left join Plugs p on p.RefillPointId = rp.RefillPointId
where 1=1
    and c.Active = 'Yay'
group by c.ChargerId
having plugCount = 0
order by c.ChargerId;


with cte as (
    select OperatorAbb, count(1) qnt
    from Chargers
    group by OperatorAbb
    having qnt < 6
)
select o.*, cte.qnt
from Operators o
join cte on cte.OperatorAbb = o.OperatorAbb
order by cte.qnt, o.OperatorAbb;


select strftime('%Y', InsertedDate), count(1)
from Chargers
group by strftime('%Y', InsertedDate);


select
    strftime('%m', InsertedDate) as Month,
    count(1) as Qty
from Chargers
where strftime('%Y', InsertedDate) = '2026'
group by month
order by month;


select p.*
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
join Operators o on o.OperatorAbb = c.OperatorAbb
where o.OperatorAbb = 'IOY'
order by c.ChargerId
limit 100;


select City, count(1) Qty
from Chargers
group by City
order by Qty desc, City asc;


with
countAllChargers as (
    select count(1) total
    from Chargers
    where CountryIso = 'PT'
        and Status = 'Present'
),
cte1 as (
    select
        o.OperatorAbb 'Operator',
        o.OperatorName,
        count(c.OperatorAbb) as 'Qty'
    from Operators o
    left join Chargers c on c.OperatorAbb = o.OperatorAbb
        and o.CountryIso = 'PT'
        and c.Status = 'Present'
    group by o.OperatorAbb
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


alter table Chargers
rename column DeployDate to InsertedDate;

update Chargers
set InsertedDate = '2025-01-02'
where InsertedDate < '2018-01-01';

select ChargerId,
    OperatorAbb,
    City,
    Lat,
    Lon
from Chargers c
where c.InsertedDate = date('now')
order by ChargerId;


select d.Distrito, count(1) Qty
from Chargers c
join Concelhos cc on cc.Alias = c.City
join Distritos d on d.Id = cc.Distrito
group by d.Id
order by Qty desc, d.Distrito asc;


update Concelhos
set Alias = 'Lagoa, Faro',
    Concelho = 'Lagoa'
where Id = '0806';

update Concelhos
set Alias = 'Lagoa, Azores',
    Concelho = 'Lagoa'
where Id = '4201';

update Concelhos
set Alias = 'Calheta, Madeira',
    Concelho = 'Calheta'
where Id = '3101';

update Concelhos
set Alias = 'Calheta, Azores',
        Concelho = 'Calheta'
where Id = '4501';

select *
from Concelhos
where Id in ('0806', '4201', '3101', '4501');


select c.ChargerId, c.Status
from Chargers c
left outer join RefillPoints rp on rp.ChargerId = c.ChargerId
left outer join Plugs p on p.RefillPointId = rp.RefillPointId
where p.PlugId is null;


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
        where c.InsertedDate >= date('now', '-29 days')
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


select *
from Chargers
order by InsertedDate desc;


-- Check Chargers absent from NAP
select *
from Chargers
where Status = 'Removed'
order by InsertedDate desc;

-- Check Chargers absent from NAP for more than 90 days
select *
from Chargers
where Status = 'Removed'
    and InsertedDate < date('now', '-90 days')
order by InsertedDate desc;

-- Delete Chargers absent from NAP for more than 90 days
delete
from Plugs
where ChargerId in (
    select ChargerId
    from Chargers
    where Status = 'Removed'
        and InsertedDate < date('now', '-90 days')
);

with
klsChargers as (
    select *
    from Chargers c
    where c.OperatorAbb in ('KLS')
        and c.Status = 'Present'
),
galpChargers as (
    select *
    from Chargers c
    where c.OperatorAbb in ('GLP')
        and c.Status = 'Present'
)
select
    k.ChargerId as 'Id KLS',
        k.Lat ||',' || k.Lon 'geoKLC',
    g.ChargerId as 'Id GLP'
        , g.Lat ||',' || g.Lon 'geoGLP'
from klsChargers k
join galpChargers g on abs(g.Lat - k.Lat) < 0.0013
    and abs(g.Lon - k.Lon) < 0.0013
where
    cast(substr(k.ChargerId, 5, 5) as integer) < cast(substr(g.ChargerId, 5, 5) as integer)
    and substr(g.ChargerId, 5, 1) <> '9'
order by k.ChargerId;

-- Installed power per Operator
select o.OperatorAbb, o.OperatorName, sum(p.MaxPower)/1000 'Total Power (kW)'
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
join Operators o on o.OperatorAbb = c.OperatorAbb
where o.CountryIso = 'PT'
    and c.Status = 'Present'
group by o.OperatorAbb, o.OperatorName
order by sum(p.MaxPower) desc;

-- Installed power per Operator aggregating Galp OPCs
with
galpGroupData as (
    select 'GRG' OperatorAbb, 'Grupo Galp (GLP+GLG+MLT)' OperatorName, sum(p.MaxPower)/1000 total
    from Plugs p
    join RefillPoints rp on rp.RefillPointId = p.RefillPointId
    join Chargers c on c.ChargerId = rp.ChargerId
    join Operators o on o.OperatorAbb = c.OperatorAbb
    where o.OperatorAbb in ('GLP', 'GLG', 'MLT')
        and o.CountryIso = 'PT'
        and c.Status = 'Present'
),
allDataExpectGalp as (
    select o.OperatorAbb, o.OperatorName, sum(p.MaxPower)/1000 total
    from Plugs p
    join RefillPoints rp on rp.RefillPointId = p.RefillPointId
    join Chargers c on c.ChargerId = rp.ChargerId
    join Operators o on o.OperatorAbb = c.OperatorAbb
    where o.OperatorAbb not in ('GLP', 'GLG', 'MLT')
        and o.CountryIso = 'PT'
        and c.Status = 'Present'
    group by o.OperatorAbb, o.OperatorName
)
select OperatorAbb, OperatorName, total 'Total Power (kW)'
from galpGroupData
union
select OperatorAbb, OperatorName, total 'Total Power (kW)'
from allDataExpectGalp
order by total desc;


-- Active chargers per Operator aggregating Galp OPCs
with
countAllChargers as (
    select count(1) total
    from Chargers
    where CountryIso = 'PT'
        and Status = 'Present'
),
galpGroupData as (
    select
        'GRG' as 'OperatorAbb',
        'Grupo Galp (GLP+GLG+MLT)' as 'OperatorName',
        count(c.ChargerId) as 'Qty'
    from Chargers c
    join Operators o on o.OperatorAbb = c.OperatorAbb
    where c.OperatorAbb in ('GLP', 'GLG', 'MLT')
        and o.CountryIso = 'PT'
        and c.Status = 'Present'
),
allDataExpectGalp as (
    select
        o.OperatorAbb,
        o.OperatorName,
        count(c.OperatorAbb) as 'Qty'
    from Operators o
    left join Chargers c on c.OperatorAbb = o.OperatorAbb
        and o.CountryIso = 'PT'
        and c.Status = 'Present'
    where o.OperatorAbb not in ('GLP', 'GLG', 'MLT')
    group by o.OperatorAbb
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

select c.InsertedDate, p.*
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
where 1=1
    and c.InsertedDate = '2026-05-23'
order by c.ChargerId, p.PlugId;

select c.InsertedDate, p.*
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
where 1=1
    --and c.InsertedDate = '2026-05-23'
    and c.ChargerId in (
        'ALQ-00025',
        'SMG-00013',
        'STS-00026',
        'TRF-00020',
        'VNF-00045',
        'VNF-00063'
    )
order by c.ChargerId, p.PlugId;


select c.InsertedDate, p.*
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
where 1=1
    and c.ChargerId in (
        'CDN-00008'
    )
order by c.ChargerId, p.PlugId;


select c.ChargerId, count(p.PlugId)
from Plugs p
join RefillPoints rp on rp.RefillPointId = p.RefillPointId
join Chargers c on c.ChargerId = rp.ChargerId
where 1=1
and c.OperatorAbb = 'FCT'
and c.ChargerId = 'CDN-00008'
group by c.ChargerId
order by count(p.PlugId) desc;


select *
from Chargers c
where abs(c.Lat - 37.150528) < 0.03
    and abs(c.Lon - -8.364667) < 0.03

with
cs1 as (
    select *
    from Chargers
),
cs2 as (
    select *
    from Chargers
)
select
    cs1.ChargerId as 'Id1', cs1.Lat || ',' || cs1.Lon 'geo1', cs1.Active
    , cs2.ChargerId as 'Id2', cs2.Lat || ',' || cs2.Lon 'geo2', cs2.Active
from cs1
join cs2 on cs1.Lat = cs2.Lat and cs1.Lon = cs2.Lon
    --cs2 on abs(cs1.Lat - cs2.Lat) < 0.0001
    --and abs(cs1.Lon - cs2.Lon) < 0.0001
    and cs1.ChargerId <> cs2.ChargerId
where 1=1
    and cs1.Active = 'Yay' and cs2.Active = 'Nay'
    and cast(substr(cs1.ChargerId, 5, 5) as integer) > cast(substr(cs2.ChargerId, 5, 5) as integer)
    and cs2.ChargerId not like 'MOBI%'
order by cs2.ChargerId;
