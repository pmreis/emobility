create table Countries (
    CountryIso char(2) primary key,
    CountryName varchar(50) not null,
    DatexFormat varchar(10) not null,     -- 'XML' or 'JSON' (DATEX II encoding)
    SourceUrl varchar(500) not null,
    LastDataHash char(64) null,           -- SHA-256 hex of last ingested static payload
    LastUpdateDate date null
);

create table Operators (
    OperatorAbb char(3) not null,
    OperatorOtherAbb varchar(10) null,
    OperatorName varchar(50) not null,
    CountryIso char(2) not null,
    Tin varchar(20) null, -- Tax Identification Number
    Phone varchar(20) null,
    primary key (CountryIso, OperatorAbb),
    foreign key (CountryIso) references Countries(CountryIso)
);

create table Chargers (
    ChargerId varchar(64) primary key,
    CountryIso char(2) not null,
    OperatorAbb char(3) not null,
    City varchar(100) not null,
    InsertedDate date not null,
    Active varchar(20) not null default 'Present',
    Lat float not null,
    Lon float not null,
    foreign key (CountryIso, OperatorAbb) references Operators(CountryIso, OperatorAbb)
);

create table RefillPoints (
    RefillPointId varchar(64) not null,
    ChargerId varchar(64) not null,
    MaxPower integer null,                -- Watts from DATEX maximumDeliveryAmount when present
    primary key (RefillPointId, ChargerId),
    foreign key (ChargerId) references Chargers(ChargerId)
);

create index idx_RefillPoints_ChargerId on RefillPoints (ChargerId);

create table Plugs (
    PlugId varchar(64) not null,          -- RefillPointId for 1st connector, RefillPointId#<n> for 2nd+
    ChargerId varchar(64) not null,
    RefillPointId varchar(64) not null,
    PlugDesign varchar(30) not null,
    Voltage integer default 400 not null,
    Current integer default 16 not null,
    MaxPower integer default 11000 not null,
    primary key (PlugId, ChargerId),
    foreign key (ChargerId) references Chargers(ChargerId),
    foreign key (RefillPointId, ChargerId) references RefillPoints(RefillPointId, ChargerId)
);

create index idx_Plugs_ChargerId on Plugs (ChargerId);
create index idx_Plugs_RefillPoint on Plugs (RefillPointId, ChargerId);

create table TempChargers (
    ChargerId varchar(64) primary key
);

create table Distritos (
    Id char(2) primary key,
    Distrito varchar(30) not null
);

create table Concelhos (
    Id char(4) primary key,
    Concelho varchar(40) not null,
    Distrito char(2) not null,
    Alias varchar(50) null,
    foreign key(Distrito) references Distritos(Id)
);

create table ParseErrors (
    ChargerId varchar(64) not null,
    Error varchar(250) not null,
    LoggedDate date not null,
    primary key (ChargerId, Error)
);