"""Linux StatusNotifierItem with a D-Bus menu, without a GTK dependency."""
import os
from functools import partial

from dbus_next import Message, MessageType, PropertyAccess, Variant
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, dbus_property, method, signal

WATCHER = 'org.kde.StatusNotifierWatcher'
READ = PropertyAccess.READ


class Indicator(ServiceInterface):
    def __init__(self, desktop):
        super().__init__('org.kde.StatusNotifierItem')
        self.desktop = desktop

    @dbus_property(access=READ)
    def Category(self) -> 's':
        return 'ApplicationStatus'

    @dbus_property(access=READ)
    def Id(self) -> 's':
        return 'alfred'

    @dbus_property(access=READ)
    def Title(self) -> 's':
        return self.desktop.title

    @dbus_property(access=READ)
    def ToolTip(self) -> '(sa(iiay)ss)':
        return ['', [], 'Alfred', self.desktop.title]

    @signal()
    def NewToolTip(self):
        pass

    @signal()
    def NewTitle(self):
        pass

    @dbus_property(access=READ)
    def IconName(self) -> 's':
        return 'applications-utilities'

    @dbus_property(access=READ)
    def Status(self) -> 's':
        return 'Active'

    @dbus_property(access=READ)
    def Menu(self) -> 'o':
        return '/Menu'

    @dbus_property(access=READ)
    def ItemIsMenu(self) -> 'b':
        return True

    @method()
    def Activate(self, x: 'i', y: 'i'):
        self.desktop.open()


class Menu(ServiceInterface):
    def __init__(self, desktop):
        super().__init__('com.canonical.dbusmenu')
        self.desktop = desktop
        self.revision = 0
        self.serial = 0
        self.refresh()

    def refresh(self):
        self.revision += 1
        self.actions = {}
        self.nodes = {0: [0, {}, []]}

        def add(parent, label, action=None, submenu=False):
            self.serial += 1
            ident = self.serial
            props = {'label': Variant('s', label), 'enabled': Variant('b', bool(action or submenu))}
            if submenu:
                props['children-display'] = Variant('s', 'submenu')
            node = [ident, props, []]
            self.nodes[ident] = node
            self.nodes[parent][2].append(Variant('(ia{sv}av)', node))
            if action:
                self.actions[ident] = action
            return ident

        add(0, 'Open Alfred', self.desktop.open)
        for key, menu in self.desktop.menus:
            group = add(0, f'{menu.name} — {menu.status}', submenu=True)
            add(group, menu.status)
            for action in menu.actions:
                callback = partial(self.desktop.dispatch, key, action.key)
                add(group, action.label, callback if action.enabled else None)
        add(0, 'Quit Alfred', self.desktop.quit)
        self.LayoutUpdated(self.revision, 0)
        if hasattr(self, 'indicator'):
            self.indicator.NewTitle()
            self.indicator.NewToolTip()

    @dbus_property(access=READ)
    def Version(self) -> 'u':
        return 3

    @signal()
    def LayoutUpdated(self, revision, parent) -> 'ui':
        return [revision, parent]

    @method()
    def GetLayout(self, parent: 'i', depth: 'i', names: 'as') -> 'u(ia{sv}av)':
        return [self.revision, self.nodes[parent]]

    @method()
    def GetGroupProperties(self, ids: 'ai', names: 'as') -> 'a(ia{sv})':
        return [[i, self.nodes[i][1]] for i in ids or self.nodes if i in self.nodes]

    @method()
    def AboutToShow(self, ident: 'i') -> 'b':
        return False

    @method()
    def Event(self, ident: 'i', event: 's', data: 'v', stamp: 'u'):
        if event == 'clicked' and ident in self.actions:
            self.actions[ident]()


async def register(desktop):
    bus = await MessageBus().connect()
    name = f'org.kde.StatusNotifierItem-{os.getpid()}-1'
    await bus.request_name(name)
    menu = Menu(desktop)
    bus.export('/Menu', menu)
    menu.indicator = Indicator(desktop)
    bus.export('/StatusNotifierItem', menu.indicator)
    reply = await bus.call(Message(destination=WATCHER, path='/StatusNotifierWatcher',
                                   interface=WATCHER, member='RegisterStatusNotifierItem',
                                   signature='s', body=[name]))
    if reply.message_type == MessageType.ERROR:
        bus.disconnect()
        return None
    menu.bus = bus
    return menu
