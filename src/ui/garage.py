"""Responsive, text-only Garage cards. All ordinary filters are direct controls."""
import copy
from PySide6.QtCore import Qt,QSize
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QGridLayout,QLabel,QPushButton,
    QLineEdit,QListWidget,QListWidgetItem,QListView,QAbstractItemView,QSplitter,QScrollArea)
from core.garage import NATIONS,CLASSES,SYMBOLS,TYPES,SORTS,DEFAULT_FILTERS,nation,cls,vehicle_type,title,select_rows

def label(value=''):
    w=QLabel(value);w.setTextFormat(Qt.TextFormat.PlainText);w.setWordWrap(True);return w
def text(v):
    if v is None:return 'Unavailable'
    if type(v) is bool:return 'Yes' if v else 'No'
    if type(v) is int:return f'{v:,}'
    return str(v)
def item(v,shell=False):
    if v is None:return 'Empty'
    t=v['name'] or 'Item '+str(v['id'])
    if shell:t+=' × '+text(v['count'])
    return t

class GaragePage(QWidget):
    def __init__(self,w):
        super().__init__();self.window=w;self.accounts=None;self.key=None;self.identity=None
        self.prefs=copy.deepcopy(DEFAULT_FILTERS);self.protected=set();self.visible_rows={};self.token=None;self.detail_token=None;self.loading=False
        outer=QVBoxLayout(self);outer.setContentsMargins(12,10,12,10);outer.setSpacing(5)
        heading=QHBoxLayout();h=label('Garage');h.setObjectName('heading');heading.addWidget(h)
        heading.addStretch();self.count=label('Owned: —  |  Slots: —  |  Free: —');heading.addWidget(self.count);outer.addLayout(heading)
        self.status=label('No saved garage');self.status.setObjectName('muted');outer.addWidget(self.status)
        top=QHBoxLayout();self.search=QLineEdit();self.search.setPlaceholderText('Search owned tanks');self.search.setMaxLength(128);top.addWidget(self.search,1)
        self.reset=QPushButton('Reset filters');top.addWidget(self.reset);self.reset.clicked.connect(self.reset_filters);outer.addLayout(top)
        self.controls={}
        self.filter_rows=[]
        def group(key,caption,options,columns,multi=False):
            frame=QWidget();layout=QHBoxLayout(frame);layout.setContentsMargins(0,0,0,0);layout.setSpacing(5)
            cap=label(caption);cap.setMinimumWidth(68);layout.addWidget(cap)
            grid=QGridLayout();grid.setContentsMargins(0,0,0,0);grid.setSpacing(3)
            buttons={}
            for i,(value,name) in enumerate(options):
                b=QPushButton(name);b.setCheckable(True);b.setStyleSheet('padding: 3px 5px; font-size: 12px;');b.setMinimumWidth(0)
                b.clicked.connect(lambda checked=False,k=key,v=value,m=multi:self.choose(k,v,m))
                grid.addWidget(b,i//columns,i%columns);buttons[value]=b
            layout.addLayout(grid,1);outer.addWidget(frame);self.controls[key]=buttons;self.filter_rows.append(frame)
        group('nation','Nation',[('All','All')]+[(n,n if n!='Czechoslovakia' else 'Czech.') for n in NATIONS]+[('Unknown','Unknown')],7)
        group('tiers','Tier',[(0,'All')]+[(i,t) for i,t in enumerate(('I','II','III','IV','V','VI','VII','VIII','IX','X','XI'),1)],12,True)
        group('classes','Class',[('All','All')]+[(c,SYMBOLS[c]+' '+c) for c in CLASSES.values()]+[('Unknown','?')],7,True)
        group('vehicle_type','Type',[('All','All')]+[(t,t) for t in TYPES],6)
        bottom=QHBoxLayout();bottom.addWidget(label('Sort'))
        self.controls['sort']={}
        for value in SORTS:
            b=QPushButton(value);b.setCheckable(True);b.setStyleSheet('padding: 3px 8px;');b.clicked.connect(lambda checked=False,v=value:self.choose('sort',v,False))
            bottom.addWidget(b);self.controls['sort'][value]=b
        bottom.addStretch()
        self.protect_filter=QPushButton('Protected only');self.protect_filter.setCheckable(True);self.protect_filter.clicked.connect(lambda checked:self.choose('protected',bool(checked),False));bottom.addWidget(self.protect_filter);outer.addLayout(bottom)
        self.results=label('No vehicles');outer.addWidget(self.results)
        split=QSplitter(Qt.Orientation.Horizontal)
        self.cards=QListWidget();self.cards.setViewMode(QListView.ViewMode.IconMode);self.cards.setResizeMode(QListView.ResizeMode.Adjust)
        self.cards.setMovement(QListView.Movement.Static);self.cards.setWrapping(True);self.cards.setGridSize(QSize(194,87));self.cards.setSpacing(3);self.cards.setWordWrap(True)
        self.cards.setUniformItemSizes(True);self.cards.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.cards.setStyleSheet('QListWidget{border:0;background:#14191E;} QListWidget::item{border:1px solid #344149;border-radius:5px;background:#1C2329;padding:4px;} QListWidget::item:selected{border:2px solid #84d5ad;background:#20362e;}')
        split.addWidget(self.cards);details=QScrollArea();details.setWidgetResizable(True);details.setMinimumWidth(235)
        body=QWidget();dl=QVBoxLayout(body);dl.setContentsMargins(8,4,8,8)
        self.detail_title=label('Select a tank');self.detail_title.setObjectName('subheading');dl.addWidget(self.detail_title)
        self.protection=QPushButton('⛨ Protect tank');self.protection.setCheckable(True);self.protection.clicked.connect(self.toggle_protection);dl.addWidget(self.protection)
        self.details=label('No tank selected.');dl.addWidget(self.details);dl.addStretch();details.setWidget(body);split.addWidget(details)
        split.setStretchFactor(0,3);split.setStretchFactor(1,2);split.setSizes([650,330]);outer.addWidget(split,1)
        self.cards.currentItemChanged.connect(lambda *_:self.show_detail());self.search.textChanged.connect(self.search_changed)
        self.reflect()
        self.protection.setEnabled(False)
    def can_edit(self):
        m=getattr(self.window,'maintenance',None)
        return bool(self.accounts and self.accounts.profile and self.key==self.accounts.profile['key'] and not self.accounts.warning and not (m and (m.busy or m.updates.busy or m.updates.health)))
    def sync(self,accounts):
        self.accounts=accounts;p=accounts.profile if accounts else None
        identity=(p['key'],p['created']) if p else None
        if identity!=self.identity:
            self.identity=identity;self.key=p['key'] if p else None
            self.prefs,self.protected=accounts.garage_preferences() if accounts else (copy.deepcopy(DEFAULT_FILTERS),set())
            self.token=None;self.detail_token=None
            self.cards.clear();self.reflect()
        elif accounts:
            pref,protected=accounts.garage_preferences()
            if pref!=self.prefs or protected!=self.protected:
                self.prefs,self.protected=pref,protected;self.reflect()
        self.render()
    def reflect(self):
        self.loading=True
        try:
            self.search.setText(self.prefs['search'])
            for key,buttons in self.controls.items():
                chosen=self.prefs[key]
                for value,b in buttons.items():
                    checked=(value in chosen or not chosen and value in (0,'All')) if key in ('tiers','classes') else chosen==value
                    b.setChecked(checked)
            self.protect_filter.setChecked(self.prefs['protected'])
        finally:self.loading=False
    def persist(self):
        if self.can_edit():
            try:self.accounts.set_garage_filters(self.key,self.prefs)
            except (ValueError,OSError) as exc:self.window.module_status('Garage preferences not saved: '+str(exc))
        self.reflect();self.render()
    def choose(self,key,value,multi):
        if self.loading:return
        if multi:
            values=self.prefs[key]
            if value in (0,'All'):self.prefs[key]=[]
            elif value in values:self.prefs[key]=[v for v in values if v!=value]
            else:self.prefs[key]=values+[value]
        else:self.prefs[key]=value
        self.persist()
    def search_changed(self,value):
        if self.loading:return
        self.prefs['search']=value;self.persist()
    def reset_filters(self):
        self.prefs=copy.deepcopy(DEFAULT_FILTERS);self.persist()
    def inspected(self):
        i=self.cards.currentItem()
        return i.data(Qt.ItemDataRole.UserRole) if i else None
    def toggle_protection(self):
        r=self.visible_rows.get(self.inspected())
        if r and self.can_edit():
            try:self.accounts.protect_tank(self.key,r['tank_id'])
            except (ValueError,OSError) as exc:self.window.module_status('Protection not saved: '+str(exc))
        if self.accounts:self.prefs,self.protected=self.accounts.garage_preferences()
        self.render()
    def render(self):
        a=self.accounts;store=a.garage if a else None;d=store.data if store else None
        s=d['snapshot'] if d else None
        self.count.setText('Owned: '+text(len(s['rows']) if s else None)+'  |  Slots: '+text(s['slots'] if s else None)+'  |  Free: '+text(s['free'] if s else None))
        if d:
            from datetime import datetime
            try:when=datetime.fromtimestamp(s['observed_at']).strftime('%d/%m/%Y %H:%M:%S')
            except (ValueError,OSError,OverflowError):when='Unavailable'
            self.status.setText((store.warning or ('Live' if store.live else 'Cached'))+' · Last complete scan: '+when)
        else:self.status.setText((store.warning if store else '') or ('Waiting for a complete garage scan — install Connector Lite 0.1.4 or later if needed.' if a and a.profile else 'No recognised account.'))
        rows=s['rows'] if s else [];found=select_rows(rows,self.prefs,self.protected)
        self.visible_rows={r['inventory_id']:r for r in found}
        selected=s['selected'] if s and store.live else None
        self.results.setText(f'{len(found):,} of {len(rows):,} owned tanks' if s else 'Garage unavailable')
        cards=tuple((r['inventory_id'],title(r),nation(r),r['tier'],cls(r),vehicle_type(r),r['tank_id'] in self.protected,r['inventory_id']==selected,r['elite']) for r in found)
        token=(self.identity,cards)
        if token!=self.token and self.token and self.identity==self.token[0] and tuple(c[0] for c in cards)==tuple(c[0] for c in self.token[1]):
            for i,card in enumerate(cards):
                if card!=self.token[1][i]:
                    self.fill_card(self.cards.item(i),card)
            self.token=token
        if token!=self.token:
            inspected=self.inspected();self.cards.blockSignals(True);self.cards.setUpdatesEnabled(False)
            try:
                self.cards.clear();pick=None
                for card in cards:
                    value=QListWidgetItem();self.fill_card(value,card)
                    self.cards.addItem(value)
                    if card[0]==inspected:pick=value
                if pick is None and selected is not None:
                    for i in range(self.cards.count()):
                        candidate=self.cards.item(i)
                        if candidate.data(Qt.ItemDataRole.UserRole)==selected:pick=candidate;break
                if pick is None and self.cards.count():pick=self.cards.item(0)
                if pick is not None:self.cards.setCurrentItem(pick)
                else:self.cards.setCurrentRow(-1)
                self.token=token
            finally:self.cards.setUpdatesEnabled(True);self.cards.blockSignals(False)
        self.show_detail()
    def fill_card(self,value,card):
        inv,name,n,t,c,typ,protected,live,elite=card
        status=(' • Elite' if elite is True else '')+(' • Protected' if protected else '')+(' • In game' if live else '')
        value.setText(name+'\n'+n+' · '+('Tier '+str(t) if t is not None else 'Tier ?')+' · '+SYMBOLS[c]+' '+c+'\n'+typ+status)
        value.setData(Qt.ItemDataRole.UserRole,inv);value.setSizeHint(QSize(190,83));value.setToolTip(name+'\n'+typ+status)
        from PySide6.QtGui import QColor
        value.setForeground(QColor('#84d5ad' if live else '#E3E9ED'))
    def show_detail(self):
        r=self.visible_rows.get(self.inspected());a=self.accounts;store=a.garage if a else None
        if not r:
            self.detail_title.setText('Select a tank');self.details.setText('No tank selected.');self.protection.setEnabled(False);self.protection.setChecked(False);self.detail_token=None;return
        protected=r['tank_id'] in self.protected
        self.protection.setEnabled(self.can_edit());self.protection.setChecked(protected);self.protection.setText('⛨ Protected — click to unprotect' if protected else '⛨ Protect tank')
        cached=set(store.data['cached'].get(str(r['inventory_id']),[])) if store and store.data else set()
        token=(r,tuple(sorted(cached)),bool(store and store.live))
        if token==self.detail_token:return
        self.detail_token=token;self.detail_title.setText(title(r))
        def show(k,v):return v+(' (cached)' if k in cached else '')
        lines=[show('nation_id',nation(r))+' · '+show('tier','Tier '+text(r['tier']))+' · '+show('vehicle_class',cls(r)),
               'Type: '+vehicle_type(r)+(' (cached)' if cached&{'premium','collector','rental'} else ''),
               'Tank XP: '+show('xp',text(r['xp'])),'Elite: '+show('elite',text(r['elite'])),'',
               'Installed modules'+(' (cached)' if 'modules' in cached else '')]
        if r['modules'] is None:lines.append('Unavailable')
        else:
            for k,v in r['modules'].items():lines.append(k[0].upper()+k[1:]+': '+('Unavailable' if v is None else item(v)))
        for k,caption in (('equipment','Equipment'),('ammunition','Ammunition'),('consumables','Consumables')):
            lines+=['',caption+(' (cached)' if k in cached else '')]
            v=r[k];lines+=['Unavailable'] if v is None else ['None installed'] if not v else [str(i+1)+'. '+item(x,k=='ammunition') for i,x in enumerate(v)]
        self.details.setText('\n'.join(lines))
