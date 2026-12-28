### Warehouse Management System

A storage layer on top of ERPNext's Warehouse tree and stock ledger. It works on its own and needs only ERPNext; it adds no stock ledger of its own.

**Layout.** Tag warehouses with a role: **Building → Floor → Zone → Slot → Level**. Zones nest to any depth (zone › aisle › rack), so the tree grows with the business. A Level is one storage level or bay. Each Floor draws as **Rack** (levels stacked on a pillar) or **Parking** (bays side by side on the ground).

**Setup.** The map opens a wizard until there is a Floor. *Create a new layout* builds a building, a floor and its racks from a few numbers, with a preview of the names first; *Use my existing warehouses* maps an existing tree to roles. Later floors: *New floor with racks* in the map's sidebar.

**Generate Locations** (Warehouse form of a Floor or Zone): build a rack layout in one go from bays, tiers and rows, named by a pattern (default `A120` = bay A, tier 1, row 20). It shows a preview, and can be re-run to extend a layout.

**3D/2D view** (`/app/warehouse-3d` in desk, `/warehouse-3d` standalone):
- Fill per level is the highest of its UOM capacities and its weight limit. Over 100 % shows as *Over*; stock with no capacity set shows as *No capacity*.
- Search by item (name, code or barcode), **serial no** or **batch** across all floors: the total as ERPNext has it, what is still free, and every place, each with a pin on the map; a click opens its floor and level. In a shop the shelves and the rest of the till's warehouse are told apart, and add up to the same total.
- Refreshes live when stock posts (realtime in desk, 30-second poll standalone).
- Edit floor plans, slot positions, capacities and warehouses.

**Features you switch on** (WMS Settings, *Features* tab). All off by default; each warehouse follows its own WMS Settings, and the server refuses what is off:
- **Colour by**: a list on the map that colours levels by stock value, safety (overloaded, heavy and high), traffic, idle stock, expiry, vehicle status or count progress (levels turn green as they are counted) instead of fill. With expiry on, WMS Scan also says when a scanned batch expires. Count differences show only to users who may approve a Cycle Count. Stock value shows only to the roles you choose.
- **Warehouse Health Check** (`/app/wms-health`): idle stock, expired or expiring batches, levels over their limit and locations not counted lately, worst first. A location opens on the map. The first two work on any ERPNext warehouse, without a rack layout.
- **Replenishment**: a *Refill Rule* gives an item its picking level, a minimum and a maximum. When the level falls to the minimum, the *Refill* task in WMS Scan lists what to bring and from where, and keeps it listed until the level is full. Stock comes from the same building: the batch that expires first, then the same floor, then the smallest remainder. Expired batches, other picking levels of the item, and stock promised to orders, holds or open Pick Lists are left alone. Rules can be loaded with Data Import.
- **Wave picking**: tick several orders in the Sales Order list, then *Actions > Create Wave*. They become one ERPNext Pick List, and the order due first gets the stock first. Orders that are closed, reserved, out of stock or already on an open Pick List are left out, with the reason. Items with a Refill Rule are taken from their picking level first, if Replenishment is on. A wave holds up to 50 orders.
- **Item History**: *Where did it go?* in WMS Scan and beside a search result on the map shows the whole story of an item, serial no or batch. It reads records that already exist and stores nothing. Choose in WMS Settings which roles see who did it (Stock Manager and System Manager when none is chosen). People see only the warehouses they may see.
- **Moving Items on the Map**: open a level on the 3D map or in 2D, then drag an item onto another level, or press *Move* and choose one. Confirm the quantity (and the batch or serial nos) and it is posted as a Material Transfer. Stock promised to orders, open Pick Lists or holds stays where it is, the target's bay-type and weight rules apply, and only users who may submit Stock Entries can move. Open a building to move between its floors. A whole tote can be dragged as well; it is recorded as a Storage Bin Movement and its stock stays in it.
- **Problem Pins**: report a broken rack, a leak or a blocked aisle with photos, from WMS Scan or from a level on the map. It becomes a *Warehouse Problem*, assigned to whoever fixes it, and stays on the map as a pin until somebody marks it as fixed. Set the problem types, who gets a report that names nobody, and the days to fix it in WMS Settings.
- **Damage Photos**: *Report Damage* on a Purchase Receipt or a Gate Entry records damaged goods with photos, the supplier, the transporter and the vehicle, as proof for a claim. These reports are not pinned on the map.
- **Zone Owners**: set a *Responsible Person* on a building, floor, zone or slot; it counts for everything under it, until one further down names somebody else. *Zone owners* on the map lists each area with its person and how it is doing: levels in use, overfull, not counted in time, open problems. Choose which of these to show. A problem that names nobody goes to the person responsible there.
- **Live Wall Screen**: a full-screen map for a TV. Levels light up as goods move, next to today's moves, the picks being walked and what needs attention. *Live wall screen* on the map opens it for the building or floor you are in; with several floors it changes floor by itself. The TV's browser has to be signed in: use a user who may only read. It looks for news every 10 seconds.
- **Free to Sell**: a *Colour by* that shows what may still be sold, apart from stock promised to orders and picks.
- **Best Spot** and **Booking Levels**: name an item and a quantity on the map and the best free levels light up. Book levels for goods that are on their way; a booking ends by itself.
- **Tidy-up Plan**: a short list of moves that empties half-used levels into others with room. It needs capacities on the levels.
- **Quarantine**: nothing leaves a level with *Is Rejected Warehouse* ticked until somebody releases it.
- **Danger Check**: name the item groups that must stay apart, and mark exits and extinguishers (*Safety Point*). The map shows what stands too close.
- **Walking Route**: puts the stops of a pick in a short walking order and draws the walk on the map.
- **Task Queue**: one list in WMS Scan of picks, refills, put-aways and counts, which people take or are given.
- **Issue to Production**: WMS Scan issues the material of a Work Order from the levels it is scanned on.
- **Warehouse Replay**: a slider shows how full the warehouse was on a past day.
- **Layout Trial** and **Floor Drawings**: copy a floor, change its racks and compare the capacity before buying them; show the drawing of a floor under its racks.
- **Dock Appointments**, **Will It Fit** and **Loading Plan**: book the doors for trucks, compare box sizes with shelf sizes, and see a top view of the truck on the Delivery Trip, loaded in reverse delivery order.
- **Owner reports**: *Cost of Space*, *Space to Rent*, *When Will We Be Full*, *Slotting Suggestions* and *Supplier and Transporter Scorecard*, and a dated *Bank and Insurance Report* as PDF.
- **Client Stock, Billing and Client Window** (3PL): set *Stock Belongs To* on an item, or on a level, zone or floor. A *Client Rate* turns storage and handling into a draft Sales Invoice; the same days cannot be billed twice. A *Client Link* is a private link where a client sees only their own stock. It is shown once, expires, and can be withdrawn.
- **Tool and Rental Store**: WMS Scan lends serial-numbered equipment, takes it back and lists what is overdue.
- **Returns by Scan**: WMS Scan takes back what a customer sent, against the Delivery Note it left with. Scan the delivery, the courier label or a serial no, then each item; damaged goods go to a place of their own. It posts an ERPNext return (a Delivery Note with *Is Return*) and never takes back more than was sent. The credit note is left to accounts.
- **Shops of any kind** (food, clothes, shoes, electronics, medicine, hardware, furniture, jewellery, books, car parts, a mall): choose the *Type of Place* in a WMS Settings of the shop's own, and the features that suit it are ticked. If yours is not there, make a *Place Type* with its own names, furniture and features. A warehouse and a shop live in one app, each with its own settings.
  - *Shop Look*: the map draws shelves, clothes rails, tables, glass cases, drawers, wall hooks, pallets, fridges, tills and the entrance, with coloured departments, aisle signs, your colour and logo. The goods on them are the stock, so a gap on the map is a gap on the shelf.
  - *Stacked Floors*: the floors of a building one above the other, by *Floor Number*.
  - *Stock per Shelf from Till Sales*: ERPNext's till sells from one warehouse (*Till Sells From*, on the floor or the department) and does not know the shelf. A *Refill Rule* says what belongs on a shelf; what is left there is worked out from the last check and what was sold since. It is an estimate: *Check a shelf* in WMS Scan corrects it, and never changes ERPNext's stock.
  - *Missing from the Shelves*, the *Size Grid* for items with variants, *Sales* as a map colour, and *Live Sales*, which lights up a shelf within about ten seconds of a sale. Amounts are shown only to the roles that see stock value.
  - *Refill From*: refills for the shop also come from its main warehouse.
  - *Which shelf a sale came from*, for an item on several shelves: *Shelf Tags* are barcodes for one item on one shelf, printed from the Refill Rule; scanned at the till, they name the shelf. Without a tag, *Learn Which Shelf Sells* shares the sales out as the shelf checks showed. ERPNext lets a user search the till by barcode only with read permission on *Item Price*.
  - *Losses and Theft Watch*: keeps what each shelf check finds missing, with a reason, as a list and a map colour, and points at goods that suddenly stopped selling. *Write off* makes a draft Stock Entry. It shows that goods are missing, not who took them.
  - *Shelf Sensors and Exit Gates*: a weighing shelf, an RFID reader or a camera reports what stands on a shelf, and a gate reports serial numbers that leave without being sold. Each one is a *Shelf Device*, which sends signed JSON to `/api/method/warehouse_management.api.devices.report`; the Setup Guide has the format. Tested with made-up messages only.
- **Courier Labels**: a label with a Code 128 barcode for each closed package (100 × 150 mm by default), and a scan when the courier takes it. Tracking numbers come from the courier's sticker, or from the list they gave you (*Courier*). It does not book anything with a courier.
- **Bins View**: a third way to see the 2D map, for small parts. Each rack from the front, one readable box per bin, with a filter for empty ones.
- **Audit Trail**: records who submitted, approved, cancelled or changed stock documents, counts, tote moves, batches, places and these settings, with the old and new values. Nobody can change or delete an entry in the app, and the *Audit Trail* report shows when one was changed or removed in the database. Somebody with full access to the database could rebuild the whole chain, so write the last checksum down outside the system. Cancelling, approving a count and releasing from quarantine can each ask for a signature: a reason and the user's password again.
- **Validation Runs**: tests the site by itself and by hand and keeps a signed record. It gives you evidence; it does not by itself make a site compliant with any regulation.
- **Vehicle Yard**: for vehicles kept as serial numbers, one per bay. Registration, status and key on the map, in WMS Scan and in the *Vehicles in the Yard* report, which shows in red what stands too long. A vehicle that comes in through a Gate Entry gets the first status.
- **Offline Scanning**: WMS Scan keeps put-aways, tote moves and an open count on the phone while there is no network, and sends them afterwards. Each is done once, also when it is sent twice, and one that breaks a rule is shown with the reason. The page has to be open before the network goes; it cannot be loaded without one.
- **Ask on WhatsApp**: "Where is item X?" is answered with quantity and location. Only the numbers you list get an answer, each with the permissions of the user next to it. It needs your own WhatsApp Business account at Meta; enter its keys in the Default WMS Settings.
- **Sales Channels**: orders from Shopify become Sales Orders, and the shop is told the free stock every 10 minutes. The SKU must be the item code (orders also find a barcode). Shipping charges, taxes and the buyer's address are not copied. For Shopify, point the webhooks `orders/create` and `orders/cancelled` to `/api/method/warehouse_management.api.channels.webhook`. Any other shop can send the same JSON there with the headers `X-WMS-Channel` (the name of the Sales Channel), `X-WMS-Topic` and `X-WMS-Hmac-Sha256` (HMAC-SHA256 of the body with the signing secret, in base64), and ask for the stock at `warehouse_management.api.channels.get_stock`.
- **Practice Mode**: *Practise on demo stock* in WMS Scan teaches each task on the demo warehouse. It shows what to do next with the code to scan, or to tap where there is no scanner, and refuses real stock. Tick it in the Default WMS Settings and create the demo warehouse. Its documents belong to the company *WMS Demo*, but take their numbers from the same series as yours.
- **Demo Warehouse**: creates a sample rack hall with stock and totes, and a store of five floors with tills that sold something, in its own company, *WMS Demo*, and removes it again. The Expiry view needs batches enabled in Stock Settings.

**Rules on stock postings** (Stock Entry, Purchase Receipt, Purchase Invoice, Stock Reconciliation):
- **Bay Type**: an Item with a *Required Bay Type* may only go into levels of that type.
- **Weight limit** per level in kg (from the item's weight or kg UOM), with *Warn* or *Block*.
- **WMS Settings** (per warehouse, see below) can switch every Block to a warning (alarm mode) and add an early alarm at a chosen % of the limit.

**Totes (Storage Bin).** A movable, barcoded box with its own warehouse, so its contents are ordinary ERPNext stock. To move a tote, scan it and then its new location; no stock entry is needed, and every move is logged (Storage Bin Movement). Tote contents count at the tote's level for the 3D view, search and the rules above.

**WMS Scan** (`/app/wms-scan`, for phones and scanners):
- **Put away**: scan the item, then a level or tote. It suggests a place from Putaway Rules or where the item already is, and posts one Material Transfer.
- **Move tote**: scan the tote, then its new location.
- **Refill** (when Replenishment is on): scan the place on the list, the item, then its picking level. Each trip posts one Material Transfer; a level cannot be filled above its maximum.
- **Pick**: work through an ERPNext Pick List in walking order. Finishing ships what was picked, drafts the Delivery Note, and writes a comment on the Sales Order with what is not in this shipment. *Email Customer on Short Pick* in WMS Settings also emails the customer (off by default). In a wave, what several orders need from one place is one stop.
- **Sort** (when Wave picking is on): after a wave is picked, scan what is in your hand and the screen says how many go in which box, one box per Delivery Note. It packs as it goes; *Close Box* submits the Packing Slip. Anything no box needs is flagged to go back to stock. It counts in pieces, also for a line sold by the box. For a product bundle, scan its parts.
- **Pack**: scan a draft Delivery Note's items into packages; *Close Package* turns each into a submitted Packing Slip. For a product bundle, scan its parts.
- **Courier parcels** (when Courier Labels is on): scan a delivery to print a label for each box, then each label as the courier takes it.
- **Take back a return** (when Returns by Scan is on): scan the delivery, then what came back and where it goes.
- **Vehicle** (when the Vehicle Yard is on): scan a VIN or registration to see or change it, and a bay to move it there.
- **Check a shelf** (when Stock per Shelf is on): the shelves to check next; type or scan what stands there.
- **Count**: scan a location or tote, then everything on it, for a Cycle Count, and send it for approval. With *Suggested Counts* on, the task lists which levels to count next: a level is due after *Count Every (Days)*, and three times as often when it is busy or its last count did not match.
- **Show on the map**: scan a rack label, a tote or a serial no and the map opens there, in 3D or 2D (*Scan to See*).
- **Report a problem** (when Problem Pins is on): scan the rack label, or a tote that stands there, add photos and a note.
- **Where did it go?** (when Item History is on): scan an item, serial no or batch to see where it is now and when it was received, moved, picked, counted and shipped, newest first, also while it travelled in a tote. Counts show once they are approved.

**Cycle Count.** Count a floor, zone, slot or single level (totes included). The count is blind: counters never see expected quantities (they are at permission level 1, which only Stock Manager reads). *Send for Approval* re-reads the stock at that moment; someone other than the counter approves, and approval posts one Stock Reconciliation, dated at the count, for the rows that differ.

**Stock Hold.** A short hold on stock for a sales channel, such as a web cart (5 minutes by default, in WMS Settings). Holds lower the *available* quantity, so two carts cannot take the same last units, and they lapse on their own. API in `warehouse_management.holds`: `create_hold`, `extend_hold`, `release_hold` (one hold or a whole cart), `convert_hold` (when the order is placed), `get_available_qty`. Available = in stock − reserved for open sales orders − active holds. ERPNext's own stock documents do not check holds.

**Labels.** Print formats *WMS Location Label* (Warehouse) and *WMS Tote Label* (Storage Bin): a QR code with exactly what WMS Scan reads, the name and the location path. Select levels or totes in the list, then Print; one label per page, size in WMS Settings (100 × 50 mm by default).

**Stock by Facility** (report). Stock per item in each Building, with totals for in stock, reserved, on hold and available. Moving stock between facilities is a standard Material Transfer, or an inter-company Delivery Note and Purchase Receipt when the GSTINs differ.

**Also:**
- Floor areas with length × breadth and a computed area. **Split Area** (on the Warehouse form or in 3D) carves out a new area beside an existing one and moves stock into it.
- **Putaway Rule sync** from level capacities.
- **Gate Entry**: a generic In/Out register that posts a Material Receipt or Issue, with *Suggest Free Bay*.

The standalone page (`/warehouse-3d`) has a *← Desk* link back to the desk.

Access follows ERPNext permissions: viewing needs read on **Warehouse** and ERPNext's **Bin** (stock balances); editing needs write on **Warehouse** (Item Manager by default). Adjust in Role Permission Manager.

### Installation

You can install this app using the [bench](https://github.com/frappe/bench) CLI:

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch develop
bench install-app warehouse_management
```

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/warehouse_management
pre-commit install
```

Pre-commit is configured to use the following tools for checking and formatting your code:

- ruff
- eslint
- prettier
- pyupgrade
### CI

This app can use GitHub Actions for CI. The following workflows are configured:

- CI: Installs this app and runs unit tests on every push to `develop` branch.
- Linters: Runs [Frappe Semgrep Rules](https://github.com/frappe/semgrep-rules) and [pip-audit](https://pypi.org/project/pip-audit/) on every pull request.


### License

gpl-3.0

### Warehouse 3D

3D/2D storage visualization of the ERPNext Warehouse tree (Building → Floor → Zone → Slot → Level).
Open it from the desk at `/app/warehouse-3d` or standalone at `/warehouse-3d`. Requires ERPNext.

#### WMS Settings per warehouse

WMS Settings is a list: one record per use, e.g. *Default* and *Vehicle Yard*. A warehouse picks one on its **WMS Settings** field (desk form or Manage Warehouses).
- **Which settings apply:** a warehouse follows its own WMS Settings, else its nearest parent's, else the one marked **Default**.
- **Example:** in a tree A › B › C › D with settings on A and C, A and B follow A's settings and C and D follow C's.
- **What follows it:** every setting below, plus the weight block and alarm, hold minutes, the short-pick email (by the pick's first location) and the label size.
- **Exception:** the scan screen's default put-away source is read from the Default record.
- **For code:** `settings_for(warehouse)` and `settings_names(warehouses)` in `wms_settings.py`.

#### Display settings (WMS Settings)

- **Location Labels:** the name shown for each role, e.g. Area, Pillar, Bay and Level for a vehicle yard. Only the displayed name changes; the stored role (`wt_warehouse_type`) does not.
- **Slot Colour:**
  - **Fullest Level** (the default) colours a slot by its fullest level, as for racks.
  - **Share of Levels Used** keeps it amber while any level is free and turns it red only when all are full. Use this for stacks of single items, such as vehicles.
- **Warehouse Fields to Show:** Warehouse fieldnames, one per line, shown in the side panel for the selected level and its slot.
- **Serial No Fields to Show:** Serial No fieldnames, one per line, shown with each serial number on a level (for example a registration number). A level holding a single serial shows it, or its first listed field, instead of a quantity.

#### Extending it from another app (hooks)

- **`wm_location_search`:** each listed function is called as `fn(query)` and returns extra search hits:
  `[{"kind", "ref", "item", "warehouse", "qty"}]`. The viewer keeps only hits in warehouses the user may see.
- **`wm_location_badges`:** each listed function is called as `fn(levels, serials)`:
  - `levels` is the list of level warehouses on screen;
  - `serials` is `{level: [serial numbers on it]}`.

  It returns `{level: [{"label", "color"}]}`, where `color` is red, orange, blue or green. The badges show on the 2D level rows, in the side panel and in the level pop-up.

Location search is built in: any 3D-managed warehouse by name, closest match first.
