import sys

from os import environ

if sys.platform.startswith("win") and hasattr(sys, "_MEIPASS"):
    environ["GI_TYPELIB_PATH"] = sys._MEIPASS + r"\gi_typelibs"
    gst_plugin_dir = sys._MEIPASS + r"\gst_plugins"
    environ["GST_PLUGIN_PATH"] = gst_plugin_dir
    from os import add_dll_directory
    add_dll_directory(gst_plugin_dir)

import gi
from warnings import filterwarnings
filterwarnings("ignore", category=gi.PyGIWarning)

from gi.repository import Gtk, Gsk, Graphene, Gdk, Pango, Gio, GLib, GObject

if sys.platform == "linux" and GLib.getenv("TEST"):
    import faulthandler
    faulthandler.enable(all_threads=True)

class classproperty:
    def __init__(self, f): self.f = f
    def __get__(self, obj, owner): return self.f(owner)

class Object:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        for name, attr in list(cls.__dict__.items()):
            if not isinstance(attr, GObject.Property): continue
            getter_name = f"get_{name}"
            setter_name = f"set_{name}"
            if getter_name not in cls.__dict__:
                def f(self, n=name): return getattr(self, n)
                setattr(cls, getter_name, f)
            if setter_name not in cls.__dict__:
                def f(self, v, n=name): return setattr(self, n, v)
                setattr(cls, setter_name, f)

class Bin(Object, Gtk.Widget):
    @GObject.Property(type=Gtk.Widget)
    def child(self): return self.get_first_child()

    @child.setter
    def child(self, value):
        child = self.get_first_child()
        if child == value: return
        if child: child.unparent()
        if value: value.set_parent(self)
        self.queue_resize()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_layout_manager(Gtk.BinLayout())

    def do_dispose(self):
        child = self.get_first_child()
        if child: child.unparent()
        self.child = None

class BreakpointBin(Bin):
    def __init__(self, child=None, **kwargs):
        Gtk.Widget.__init__(self, **kwargs)
        self._setters = {}
        self._callbacks = []
        self.child = child

    def do_measure(self, orientation, for_size):
        if not self.child: return 0, 0, -1, -1
        return self.child.measure(orientation, for_size)

    def do_size_allocate(self, width, height, baseline):
        self.update_setters(width, height)
        if self.child: self.child.allocate(width, height, baseline, Gsk.Transform.new())

    def add_setter(self, obj, prop, value, at_max_width=None, at_min_width=None, at_max_height=None, at_min_height=None):
        prop = prop.replace("_", "-")
        key = (id(obj), prop)
        if key not in self._setters: self._setters[key] = [obj, prop, obj.get_property(prop), []]
        self._setters[key][3].append((value, at_max_width, at_min_width, at_max_height, at_min_height))
        self.update_setters(self.get_width(), self.get_height())

    def add_callback(self, callback, at_max_width=None, at_min_width=None, at_max_height=None, at_min_height=None):
        self._callbacks.append([callback, at_max_width, at_min_width, at_max_height, at_min_height, False])
        self.queue_allocate()

    def update_setters(self, width, height):
        for obj, prop, original, setters in self._setters.values():
            value = original
            for v, max_w, min_w, max_h, min_h in setters:
                if max_w != None and width > max_w: continue
                if min_w != None and width < min_w: continue
                if max_h != None and height > max_h: continue
                if min_h != None and height < min_h: continue
                value = v
            if obj.get_property(prop) != value: obj.set_property(prop, value)
        for item in self._callbacks:
            callback, max_w, min_w, max_h, min_h, active = item
            matches = (max_w == None or width <= max_w) and (min_w == None or width >= min_w) and (max_h == None or height <= max_h) and (min_h == None or height >= min_h)
            if matches and not active: callback()
            item[5] = matches

class JustifyMode:
    NONE = 0
    FILL = 1
    SPREAD = 2

class WrapPolicy:
    NATURAL = 0
    MINIMUM = 1

class WrapBox(Object, Gtk.Widget, Gtk.Orientable):
    orientation = GObject.Property(type=Gtk.Orientation, default=Gtk.Orientation.HORIZONTAL)
    align = GObject.Property(type=float, default=0.0, minimum=0.0, maximum=1.0)
    child_spacing = GObject.Property(type=int, default=0, minimum=0)
    justify = GObject.Property(type=int, default=JustifyMode.NONE)
    justify_last_line = GObject.Property(type=bool, default=False)
    line_homogeneous = GObject.Property(type=bool, default=False)
    line_spacing = GObject.Property(type=int, default=0, minimum=0)
    natural_line_length = GObject.Property(type=int, default=-1)
    wrap_policy = GObject.Property(type=int, default=WrapPolicy.NATURAL)
    wrap_reverse = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "wrap-box")
        super().__init__(**kwargs)
        self._children = []
        self._child_handlers = {}
        self.set_accessible_role(Gtk.AccessibleRole.GROUP)
        for prop in ("orientation", "align", "child-spacing", "justify", "justify-last-line", "line-homogeneous", "line-spacing", "natural-line-length", "wrap-policy", "wrap-reverse", "parent", "root"): self.connect(f"notify::{prop}", queue_resize)
        Task.invoke(self.queue_resize)

    def do_get_request_mode(self):
        if self.orientation == Gtk.Orientation.HORIZONTAL:
            return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH
        return Gtk.SizeRequestMode.WIDTH_FOR_HEIGHT

    def _update_expand(self):
        self.set_hexpand(any(child.compute_expand(Gtk.Orientation.HORIZONTAL) for child in self._children if child.should_layout()))
        self.set_vexpand(any(child.compute_expand(Gtk.Orientation.VERTICAL) for child in self._children if child.should_layout()))

    def _child_notify(self, child, pspec):
        self._update_expand()
        self.queue_resize()

    def _get_child_sizes(self, child, horizontal, for_size=-1):
        orientation = Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL
        minimum, natural, _, _ = child.measure(orientation, for_size)
        return minimum, natural

    def _children_in_order(self):
        children = list(self._children)
        if self.wrap_reverse:
            children.reverse()
        return children

    def append(self, child): self.insert_child_after(child, self._children[-1] if self._children else None)

    def prepend(self, child): self.insert_child_after(child, None)

    def insert_child_after(self, child, sibling):
        if not isinstance(child, Gtk.Widget):
            raise TypeError("child must be a Gtk.Widget")
        if child.get_parent() != None:
            raise ValueError("child already has a parent")
        if sibling != None and sibling not in self._children:
            raise ValueError("sibling is not a child of this WrapBox")
        index = 0 if sibling == None else self._children.index(sibling) + 1
        self._children.insert(index, child)
        child.set_parent(self)
        handlers = [child.connect(f"notify::{prop}", self._child_notify) for prop in ("hexpand", "vexpand", "visible", "halign", "valign")]
        self._child_handlers[child] = handlers
        self._update_expand()
        self.queue_resize()

    def remove(self, child):
        if child not in self._children:
            return
        self._children.remove(child)
        for handler in self._child_handlers.pop(child, []):
            if child.handler_is_connected(handler):
                child.disconnect(handler)
        child.unparent()
        self._update_expand()
        self.queue_resize()

    def remove_all(self):
        for child in self._children[:]: self.remove(child)

    def reorder_child_after(self, child, sibling):
        if child not in self._children:
            raise ValueError("child is not a child of this WrapBox")
        if sibling != None and sibling not in self._children:
            raise ValueError("sibling is not a child of this WrapBox")
        if child == sibling:
            return
        self._children.remove(child)
        index = 0 if sibling == None else self._children.index(sibling) + 1
        self._children.insert(index, child)
        self.queue_resize()

    def _make_lines(self, children, available, spacing, horizontal):
        lines = []
        line = []
        line_min = 0
        line_nat = 0
        for child in children:
            if not child.should_layout():
                continue
            minimum, natural = self._get_child_sizes(child, horizontal)
            next_min = line_min + (spacing if line else 0) + minimum
            next_nat = line_nat + (spacing if line else 0) + natural
            limit = next_nat if self.wrap_policy == WrapPolicy.NATURAL else next_min
            if line and limit > available:
                lines.append(line)
                line = []
                line_min = 0
                line_nat = 0
            line.append(child)
            line_min += (spacing if len(line) > 1 else 0) + minimum
            line_nat += (spacing if len(line) > 1 else 0) + natural
        if line:
            lines.append(line)
        return lines

    def _get_line_metrics(self, line, horizontal, main_sizes=None):
        metrics = []
        for i, child in enumerate(line):
            main_min, main_nat = self._get_child_sizes(child, horizontal)
            main_size = main_sizes[i] if main_sizes != None else main_nat
            cross_min, cross_nat = self._get_child_sizes(child, not horizontal, main_size)
            metrics.append((main_min, main_nat, cross_min, cross_nat))
        return metrics

    def _get_lines(self, children, available, horizontal):
        lines = self._make_lines(children, available, self.child_spacing, horizontal)
        return lines, [self._get_line_metrics(line, horizontal) for line in lines]

    def do_measure(self, orientation, for_size):
        horizontal = self.orientation == Gtk.Orientation.HORIZONTAL
        main_axis = (orientation == Gtk.Orientation.HORIZONTAL) == horizontal
        children = [child for child in self._children_in_order() if child.should_layout()]
        if not children:
            return 0, 0, -1, -1
        if main_axis:
            minimum = 0
            natural = 0
            for child in children:
                child_min, child_nat = self._get_child_sizes(child, horizontal)
                minimum = max(minimum, child_min)
                natural += child_nat
            natural += self.child_spacing * max(0, len(children) - 1)
            if self.natural_line_length >= 0:
                natural = min(natural, self.natural_line_length)
            return minimum, natural, -1, -1
        available = for_size if for_size >= 0 else self.natural_line_length
        if available < 0:
            available = sum(self._get_child_sizes(child, horizontal)[1] for child in children)
            available += self.child_spacing * max(0, len(children) - 1)
        lines = self._make_lines(children, available, self.child_spacing, horizontal)
        line_sizes = []
        for line in lines:
            main_sizes = []
            for child in line:
                child_min, child_nat = self._get_child_sizes(child, horizontal)
                main_sizes.append(child_nat if self.wrap_policy == WrapPolicy.NATURAL else min(child_nat, max(child_min, available)))
            metrics = self._get_line_metrics(line, horizontal, main_sizes)
            line_sizes.append((max(item[2] for item in metrics), max(item[3] for item in metrics)))
        if self.line_homogeneous and line_sizes:
            minimum = max(item[0] for item in line_sizes) * len(lines)
            natural = max(item[1] for item in line_sizes) * len(lines)
        else:
            minimum = sum(item[0] for item in line_sizes)
            natural = sum(item[1] for item in line_sizes)
        spacing = self.line_spacing * max(0, len(lines) - 1)
        return minimum + spacing, natural + spacing, -1, -1

    def _allocate_widget(self, child, x, y, width, height):
        width = max(0, width)
        height = max(0, height)
        child_width = width
        child_height = height
        if child.get_halign() != Gtk.Align.FILL:
            _, natural = self._get_child_sizes(child, True, height)
            child_width = min(width, natural)
            if child.get_halign() == Gtk.Align.CENTER:
                x += (width - child_width) // 2
            elif child.get_halign() == Gtk.Align.END:
                x += width - child_width
        if child.get_valign() != Gtk.Align.FILL:
            _, natural = self._get_child_sizes(child, False, width)
            child_height = min(height, natural)
            if child.get_valign() == Gtk.Align.CENTER:
                y += (height - child_height) // 2
            elif child.get_valign() == Gtk.Align.END:
                y += height - child_height
        point = Graphene.Point()
        point.init(float(x), float(y))
        transform = Gsk.Transform.new().translate(point)
        child.allocate(child_width, child_height, -1, transform)

    def do_size_allocate(self, width, height, baseline):
        horizontal = self.orientation == Gtk.Orientation.HORIZONTAL
        main_size = width if horizontal else height
        cross_size = height if horizontal else width
        children = [child for child in self._children_in_order() if child.should_layout()]
        if not children: return
        lines = self._make_lines(children, main_size, self.child_spacing, horizontal)
        line_sizes = []
        line_metrics = []
        for line in lines:
            sizes = []
            for child in line:
                child_min, child_nat = self._get_child_sizes(child, horizontal)
                sizes.append(child_nat if self.wrap_policy == WrapPolicy.NATURAL else min(child_nat, max(child_min, main_size)))
            metrics = self._get_line_metrics(line, horizontal, sizes)
            line_metrics.append(metrics)
            line_sizes.append(max(item[3] for item in metrics))
        if self.line_homogeneous and line_sizes:
            line_sizes = [max(line_sizes)] * len(lines)
        total_cross = sum(line_sizes) + self.line_spacing * max(0, len(lines) - 1)
        remaining_cross = max(0, cross_size - total_cross)
        cross_expand = [any(child.compute_expand(Gtk.Orientation.VERTICAL if horizontal else Gtk.Orientation.HORIZONTAL) for child in line) for line in lines]
        cross_expand_count = sum(cross_expand)
        cross_extras = [0] * len(lines)
        if cross_expand_count:
            extra = remaining_cross // cross_expand_count
            remainder = remaining_cross % cross_expand_count
            for i, expands in enumerate(cross_expand):
                if expands:
                    cross_extras[i] = extra
                    if remainder:
                        cross_extras[i] += 1
                        remainder -= 1
        cross_position = 0
        for line_index, line in enumerate(lines):
            metrics = line_metrics[line_index]
            count = len(line)
            sizes = [item[1] for item in metrics]
            gaps = [self.child_spacing] * max(0, count - 1)
            if self.wrap_policy == WrapPolicy.MINIMUM:
                for i, child in enumerate(line):
                    sizes[i] = min(sizes[i], max(metrics[i][0], main_size - sum(metrics[j][1] for j in range(count) if j != i) - sum(gaps)))
            remaining = max(0, main_size - sum(sizes) - sum(gaps))
            expand = [child.compute_expand(Gtk.Orientation.HORIZONTAL if horizontal else Gtk.Orientation.VERTICAL) for child in line]
            expand_count = sum(expand)
            justify = self.justify
            if line_index == len(lines) - 1 and not self.justify_last_line:
                justify = JustifyMode.NONE
            if expand_count:
                extra = remaining // expand_count
                remainder = remaining % expand_count
                for i, expands in enumerate(expand):
                    if expands:
                        sizes[i] += extra
                        if remainder:
                            sizes[i] += 1
                            remainder -= 1
            elif justify == JustifyMode.FILL and count:
                extra = remaining // count
                remainder = remaining % count
                for i in range(count):
                    sizes[i] += extra
                    if remainder:
                        sizes[i] += 1
                        remainder -= 1
            elif justify == JustifyMode.SPREAD:
                if count == 1:
                    sizes[0] += remaining
                elif gaps:
                    extra = remaining // len(gaps)
                    remainder = remaining % len(gaps)
                    for i in range(len(gaps)):
                        gaps[i] += extra
                        if remainder:
                            gaps[i] += 1
                            remainder -= 1
            used = sum(sizes) + sum(gaps)
            offset = max(0, main_size - used)
            if justify == JustifyMode.NONE:
                offset = int(offset * self.align)
            else:
                offset = 0
            line_cross = line_sizes[line_index] + cross_extras[line_index]
            main_position = offset
            for i, child in enumerate(line):
                if horizontal: self._allocate_widget(child, main_position, cross_position, sizes[i], line_cross)
                else: self._allocate_widget(child, cross_position, main_position, line_cross, sizes[i])
                main_position += sizes[i]
                if i < len(gaps):
                    main_position += gaps[i]
            cross_position += line_cross + self.line_spacing

class TimedAnimation(Object, GObject.Object):
    @GObject.Signal
    def done(self): return
    widget = GObject.Property(type=Gtk.Widget)
    value_from = GObject.Property(type=float)
    value_to = GObject.Property(type=float)
    duration = GObject.Property(type=int)
    easing = GObject.Property(type=object)
    target = GObject.Property(type=object)
    repeat_count = GObject.Property(type=int)
    alternate = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._tick_id = 0
        self._start_time = 0
        self._elapsed = 0
        self._running = False
        self._paused = False

    @classmethod
    def new(cls, widget, value_from, value_to, duration, target): return cls(widget, value_from, value_to, duration, target)

    def set_value(self, value):
        if self.target: self.target(value)

    def play(self):
        self.reset()
        self._running = True
        self.set_value(self.value_from)
        if self.duration <= 0:
            self.skip()
            return
        self._start_time = self.widget.get_frame_clock().get_frame_time() if self.widget and self.widget.get_frame_clock() else 0
        self._tick_id = self.widget.add_tick_callback(self._on_tick)

    def pause(self):
        if not self._running or self._paused: return
        self._elapsed += self.widget.get_frame_clock().get_frame_time() - self._start_time
        if self._tick_id:
            self.widget.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._paused = True

    def resume(self):
        if not self._running or not self._paused: return
        self._start_time = self.widget.get_frame_clock().get_frame_time()
        self._tick_id = self.widget.add_tick_callback(self._on_tick)
        self._paused = False

    def reset(self):
        if self._tick_id:
            self.widget.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        self._running = False
        self._paused = False
        self._elapsed = 0
        self.set_value(self.value_from)

    def skip(self):
        if self._tick_id:
            self.widget.remove_tick_callback(self._tick_id)
            self._tick_id = 0
        reverse = self.alternate and self.repeat_count % 2 == 1
        self.set_value(self.value_from if reverse else self.value_to)
        self._running = False
        self._paused = False
        self._elapsed = 0
        self.emit("done")

    def _on_tick(self, widget, frame_clock):
        elapsed = self._elapsed + frame_clock.get_frame_time() - self._start_time
        duration = self.duration * 1000
        cycle = int(elapsed // duration)
        progress = (elapsed % duration) / duration
        if self.repeat_count >= 0 and cycle > self.repeat_count:
            reverse = self.alternate and self.repeat_count % 2 == 1
            self.set_value(self.value_from if reverse else self.value_to)
            self._tick_id = 0
            self._running = False
            self._paused = False
            self._elapsed = 0
            self.emit("done")
            return False
        if self.alternate and cycle % 2:
            progress = 1 - progress
        if self.easing:
            progress = self.easing(progress)
        else:
            progress = 1 - (1 - progress) ** 3
        self.set_value(self.value_from + (self.value_to - self.value_from) * progress)
        return True

class Data(Object, GObject.Object):
    path = GObject.Property(type=str)
    data = GObject.Property(type=object)
    readonly = GObject.Property(type=bool, default=False)
    def __init__(self, path, init="", readonly=False, vacuum=True):
        super().__init__()
        self.readonly = readonly
        self.path = path
        make_dirs(get_parent(path))
        from sqlite3 import connect
        if self.readonly:
            path = uri_encode(path) + "?immutable=1"
        self.data = connect(path, timeout=30, check_same_thread=False, autocommit=False, uri="://" in path)
        self.execute("COMMIT").close()
        if self.readonly:
            for i in ("query_only",): self.execute(f"PRAGMA {i}").close()
        else:
            for i in ("synchronous = NORMAL", "cache_size = -64000", "foreign_keys = ON", "auto_vacuum = full", "optimize = 0x10002", "secure_delete = true", "journal_mode = WAL"): self.execute(f"PRAGMA {i}").close()
        if not self.readonly:
            if vacuum: self.execute("VACUUM").close()
            if init: self.parse_init(init)

    def parse_init(self, init):
        if isinstance(init, str): return self.data.executescript(init).close()
        for item in init:
            if isinstance(item, str):
                self.data.executescript(item.rstrip(";") + ";").close()
                continue
            props = {}
            table = getattr(item, "table", item.__name__.rstrip("s") + "s")
            if hasattr(item, "get_data_properties"):
                l = item.get_data_properties()
            else:
                l = item.properties if hasattr(item, "properties") else item.list_properties()
            for i in l:
                name = (i if isinstance(i, str) else i.name).replace("-", "_")
                prop = getattr(item, name, None)
                if not prop and hasattr(item, "find_property") and item.find_property(name.replace("_", "-")):
                    prop = item.find_property(name.replace("_", "-"))
                title = getattr(prop, "nick", None) or name.replace("_", " ").title()
                t = getattr(getattr(prop, "type", False) or getattr(prop, "value_type", False), "name", "")
                ty = ""
                if title == "NONE": continue
                if t == "gdouble":
                    ty = "REAL"
                if t == "gchararray":
                    ty = "TEXT"
                if t in ("gint", "gboolean"):
                    ty = "INTEGER"
                key = {"Name": title, "Type": ty, "Rest": ""}
                if hasattr(prop, "get_default_value"):
                    default = prop.get_default_value()
                else:
                    default = getattr(prop, "default", None)
                if t == "gboolean" and default != None:
                    key["Rest"] += f"NOT NULL DEFAULT {int(default)}"
                elif type(default) == int:
                    key["Rest"] += f"DEFAULT {default}"
                elif t == "gchararray" and default != None:
                    key["Rest"] += f"DEFAULT \"{default}\""
                key["Rest"] = key["Rest"].strip()
                d = getattr(item, "properties_extra", {}).get(title, False)
                if d:
                    key["Rest"] = (key["Rest"] + " " + d).strip()
                props[name] = key
            indexes = []
            if hasattr(item, "indexes"):
                for i in item.indexes:
                    index = (i, ) if isinstance(i, str) else i
                    index = [props[i]["Name"] for i in index]
                    indexes.append(f"CREATE INDEX IF NOT EXISTS \"{table} {' '.join(index)}\" ON {table}({', '.join(['\"' + i + '\"' for i in index])})")
            table_columns_init = "(" + ", ".join([" ".join([f"\"{i['Name']}\""] + ([i["Type"]] if i["Type"] else []) + ([i["Rest"]] if i["Rest"] else [])).strip() for i in props.values()]) + ")"
            self.execute(f"CREATE TABLE IF NOT EXISTS \"{table}\" {table_columns_init}").close()
            columns = [i["Name"] for i in props.values()]
            table_columns = self.columns(table)
            if table_columns != columns:
                print("Data: Updating", table)
                self.execute(f"CREATE TABLE \"{table}2\" {table_columns_init}").close()
                l1 = [i for i in table_columns if i in columns]
                l2 = list(l1)
                if table == "Tabs" and "Tab View" in columns and "TabView" in table_columns:
                    l1.append("Tab View")
                    l2.append("TabView")
                self.execute(f"INSERT INTO \"{table}2\" ({', '.join([f'\"{i}\"' for i in l1])}) SELECT {', '.join([f'\"{i}\"' for i in l2])} FROM \"{table}\"").close()
                self.execute(f"DROP TABLE \"{table}\"").close()
                self.execute(f"ALTER TABLE \"{table}2\" RENAME TO \"{table}\"").close()
            for i in indexes: self.execute(i).close()
            self.commit()

    def columns(self, table):
        c = self.execute("PRAGMA table_info(\"" + table + "\")")
        v = c.fetchall()
        c.close()
        return [i[1] for i in v]

    def tables(self):
        c = self.execute("SELECT name FROM sqlite_master WHERE type = \"table\" AND name NOT LIKE \"sqlite_%\"")
        v = c.fetchall()
        c.close()
        return [i[0] for i in v]

    def update(self, table="", column="*", value=None, conditions="", conds=()):
        if self.readonly: return
        if column != "*":
            column = f'"{column}"'
        t = f'UPDATE "{table}" SET {column} = ? WHERE {conditions}'
        self.execute(t, [value, *conds]).close()
        self.commit()

    def delete(self, table="", conditions="", conds=()):
        if self.readonly: return
        self.execute(f"DELETE FROM '{table}' WHERE {conditions}", conds).close()
        self.commit()

    def new(self, table="", names=(), values=()):
        if self.readonly: return
        self.execute("INSERT INTO '" + table + "' " + (('(' + ', '.join("'" + i + "'" for i in names) + ') ') if names else '') + "VALUES(" + ', '.join('?' for _ in values) + ")", values).close()
        self.commit()

    def exists(self, table="", conditions="", conds=()):
        c = self.execute(f"SELECT EXISTS(SELECT 1 FROM '{table}'{(' WHERE ' + conditions) if conditions else ''})", conds)
        v = c.fetchall()
        c.close()
        return all(all(i) for i in v) if v else False

    def get(self, names=None, values=(), table="", column="*", conditions="", conds=(), return_dict=False):
        self.set_default(table=table, conditions=conditions, conds=conds, names=names, values=values)
        return self.read(table=table, column=column, conditions=conditions, conds=conds, return_dict=return_dict)

    def read(self, table="", column="*", conditions="", conds=(), force_tuple=False, return_dict=False):
        if return_dict:
            self.data.row_factory = self.__class__.dict_factory
        if column != "*":
            column = f'"{column}"'
        t = f'SELECT {column} FROM "{table}"{((" WHERE " + conditions) if conditions else "")}'
        c = self.execute(t, conds)
        v = c.fetchall()
        c.close()
        if v and len(v) == 1:
            v = v[0]
        if v and isinstance(v, tuple) and len(v) == 1:
            v = v[0]
        self.data.row_factory = None
        if force_tuple and (isinstance(v, tuple) or isinstance(v, list)) and all(isinstance(i, tuple) and len(i) == 1 for i in v): return tuple(i[0] for i in v)
        if force_tuple and isinstance(v, list): return tuple(i for i in v)
        if force_tuple and not isinstance(v, tuple): return (v,)
        return v

    def swap(self, table, column, v1, v2):
        if self.readonly: return
        self.update(table=table, column=column, value=-1, conditions=f"{column} = ?", conds=(v1,))
        self.update(table=table, column=column, value=v1, conditions=f"{column} = ?", conds=(v2,))
        self.update(table=table, column=column, value=v2, conditions=f"{column} = ?", conds=(-1,))
        self.commit()

    def persist_action(self, group, action_name, default, table, name, conditions, conds):
        action_name = action_name.lower().replace(" ", "-")
        if isinstance(default, tuple):
            va = self.get(values=default, table=table, column=name, conditions=conditions, conds=conds)
            default = default[-1]
        else:
            va = self.get(values=(default,), table=table, column=name, conditions=conditions, conds=conds)
            if isinstance(default, float) and isinstance(va, int):
                va = float(va)
        va = "" if type(default) == str and not va else va if type(default) == float else bool(int(va)) if type(default) == bool else int(va) if type(default) == int or default.isdigit() else va
        variant = get_variant(va)
        a = Gio.SimpleAction.new_stateful(action_name, variant.get_type() if type(default) == str else None, variant)
        group.add_action(a)
        for n, vv in tuple((("table", table), ("name", name), ("conditions", conditions), ("conds", conds))): setattr(a, n, vv)
        a.connect("notify::state", self.__class__.do_persist_action, self)
        return a

    @staticmethod
    def do_persist_action(a, p, data): data.update(table=a.table, column=a.name, value=a.get_state().unpack(), conditions=a.conditions, conds=a.conds)

    def set_default(self, table="", conditions="", conds=(), names=(), values=()):
        if not self.exists(table=table, conditions=conditions, conds=conds) and not self.readonly: self.new(table=table, names=names, values=values)

    def table_clear(self, table=""):
        self.execute(f"DELETE FROM '{table}'").close()
        try: self.execute(f"UPDATE sqlite_sequence SET seq = 0 WHERE name = '{table}'").close()
        except: pass
        self.commit()

    def table_exists(self, table):
        c = self.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", table)
        v = c.fetchall()
        c.close()
        return v

    @staticmethod
    def dict_factory(c, r): return {col[0]: r[i] for i, col in enumerate(c.description)}

    def setting(self, *args, update=None):
        if isinstance(self, Data):
            if len(args) == 3:
                name, default, update = args
            else:
                name, default = args
        else:
            name = self
            self = App.default.data
            default = args[0]
            if len(args) == 2:
                update = args[1]
        if update != None: self.update(table="Settings", column="Value", value=update, conditions="Key = ?", conds=(name,))
        else:
            v = self.get(table="Settings", column="Value", conditions="Key = ?", conds=(name,), values=(name, default))
            if v and isinstance(v, str) and len(v) == 1 and v.isdigit():
                v = int(v)
            return v

    def commit(self):
        try: self.data.commit()
        except Exception as e:
            if not "no transaction is active" in str(e): print("SQL", e)

    def execute(self, *args): return self.data.execute(*args)
    def close(self): return self.data.close()

class DictSettingMeta(type):
    properties = ["key", "value"]

    def __init__(cls, name, bases, namespace, **kwargs):
        super().__init__(name, bases, namespace, **kwargs)
        if "table" not in namespace:
            cls.table = cls.__name__.rstrip("s") + "s"
        if "key" not in namespace:
            cls.key = GObject.Property(type=str, nick="Key")
        if "value" not in namespace:
            cls.value = GObject.Property(type=str, nick="Value")
        if "indexes" not in namespace:
            cls.indexes = ["key"]
        if "properties_extra" not in namespace:
            cls.properties_extra = {cls.key.nick: "PRIMARY KEY NOT NULL"}

    def get_data(cls): return App.default.data

    def __getitem__(cls, key):
        value = cls.get_data().read(table=cls.table, column=cls.value.nick, conditions=f"{cls.key.nick} = ?", conds=(key,), force_tuple=True)
        value = value[0] if value else None
        if isinstance(value, str) and len(value) == 1 and value.isdigit():
            value = int(value)
        return value

    def __setitem__(cls, key, value):
        cls.set_default(key, value)
        return cls.get_data().update(table=cls.table, conditions=f"{cls.key.nick} = ?", column=cls.value.nick, conds=(key,), value=value)

    def __delitem__(cls, key): return cls.get_data().delete(table=cls.table, conditions=f"{cls.key.nick} = ?", conds=(key,))

    def set_default(cls, key, value): return cls.get_data().set_default(table=cls.table, conditions=f"{cls.key.nick} = ?", conds=(key,), values=(key, value))

    def persist_action(cls, group, action_name, key, default_value): return cls.get_data().persist_action(App.default, action_name, (key, default_value), cls.table, cls.value.nick, f"{cls.key.nick} = ?", (key,))

class DataSetting(metaclass=DictSettingMeta):
    table = "Settings"

class ListObject(Object, GObject.Object):
    def __init__(self, d=False, **kwargs):
        super().__init__()
        if d:
            kwargs = d
        self.from_dict(kwargs, connect=True)

    def from_dict(self, d, connect=False):
        if not d: return
        d = dict((a.replace(" ", "_").lower(), b) for a, b in d.items())
        if not hasattr(self.__class__, "_props"):
            self.__class__._props = self.list_properties()
            for i in self.__class__._props:
                i.attr = i.name.replace("-", "_")
                i.name2 = (i.nick or i.attr).lower().replace(" ", "_").replace("-", "_")
                i.should_connect = hasattr(self.__class__, "changed") and hasattr(getattr(self.__class__, i.attr).fset, "__func__")
                i.f = getattr(self, f"{i.attr}_from", False)
                if i.value_type.name in ("gint", "gdouble", "gboolean"):
                    i.default = i.get_default_value()
        for i in self.__class__._props:
            if i.name2 in d:
                v = i.f(d[i.name2]) if i.f else d[i.name2]
                if connect or getattr(self, i.attr, None) != v:
                    if v == None and hasattr(i, "default"):
                        v = i.default
                    setattr(self, i.attr, v)
            if connect and i.should_connect: self.connect(f"notify::{i.name}", self.__class__.changed)

    def to_dict(self):
        v = {}
        for i in getattr(self.__class__, "properties", self.list_properties()):
            name = (i if isinstance(i, str) else i.name).replace("-", "_")
            if not hasattr(self, name): continue
            attr = getattr(self.__class__, name)
            n = attr.nick or name.replace("_", " ").title()
            v[n] = getattr(self, name)
        return v

class ListItem(Bin):
    item = GObject.Property(type=GObject.Object)
    parent_options = {"css_classes": [], "focusable": False}

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if not hasattr(cls, "factory"):
            factory = cls.factory = Gtk.SignalListItemFactory.new()
            def setup(f, l): l.set_child(cls())
            def bind(f, l):
                if not l.get_child(): return
                l.get_child().item = l.get_property("item")
                if cls.parent_options: Task.invoke(l.get_child().get_parent().set_properties, **cls.parent_options)
            def unbind(f, l):
                l.get_child().item = None
            def teardown(f, l): l.set_child(None)
            factory.connect("setup", setup)
            factory.connect("bind", bind)
            factory.connect("unbind", unbind)
            factory.connect("teardown", teardown)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bindings = []
        self.connect("notify::item", self.__class__.item_changed)

    @staticmethod
    def item_changed(self, p=None):
        for i in getattr(self, "bindings", []): i.unbind()
        self.bindings = []
        if hasattr(self, "bind") and self.item: self.bind()

class List(Object, Gio.ListStore):

    item_class = GObject.Property(type=object)
    unique = GObject.Property(type=str)
    static = GObject.Property(type=bool, default=False)

    def __init__(self, t, unique="", list=False, static=False, **kwargs):
        if t == str:
            t = Gtk.StringObject
        self._dict = {}
        super().__init__(item_class=t, item_type=t, unique=unique, static=static, **kwargs)
        if list != False:
            if not type(list) == bool: self.extend(list)
            if hasattr(self.item_class, "items_changed"): self.connect("items-changed", self.item_class.items_changed)

    def __getitem__(self, key):
        if type(key) == int:
            if 0 > key:
                key = self.get_n_items() + key
            return self.get_item(key)
        if not self.unique: return
        if self.static: return self._dict.get(key, None)
        for i in self:
            v = i.get_property(self.unique)
            if v == key: return i

    def do_dict(self):
        self._dict = dict(((i.get_property(self.unique), i) for i in self))

    def __setitem__(self, key, kwargs):
        if self[key]: return
        self.append(self.item_class(**kwargs))

    def __delitem__(self, key):
        i = self.get(key, None)
        if i: self.remove(i)

    def __iter__(self):
        for i in range(len(self)):
            i = self.get_item(i)
            if i: yield i

    def __len__(self): return self.get_property("n-items")

    def __contains__(self, i):
        if isinstance(i, int): return self.get_n_items() > i > 0
        if self.unique and isinstance(i, str): return bool(self[i])
        if isinstance(i, self.item_class): return next((it for it in self if it == i), False)
        return False

    def get(self, key, d=None): return self[key] or d

    def index(self, value):
        if self.unique and isinstance(value, str): return self.index(self[value])
        return self.find(value)[-1]

    def new_item(self, d=False, **kwargs):
        if not kwargs and isinstance(d, dict):
            kwargs = d
        i = self.item_class(**kwargs)
        return i

    def insert(self, p, d=False, **kwargs):
        if self.item_class == Gtk.StringObject and isinstance(d, str):
            i = Gtk.StringObject.new(d)
        elif d and not isinstance(d, dict):
            i = d
        else:
            i = self.new_item(d=d, **kwargs)
        if 0 > p:
            p = self.get_n_items() + p + 1
        Gio.ListStore.insert(self, p, i)
        if self.static:
            self._dict[i.get_property(self.unique)] = i
        return i

    def add(self, d=False, **kwargs): return self.insert(-1, d=d, **kwargs)

    def prepend(self, d=False, **kwargs): return self.insert(0, d=d, **kwargs)

    def append(self, d=False, **kwargs): return self.add(d=d, **kwargs)

    def extend(self, list=False):
        if list:
            if self.item_class == Gtk.StringObject and all(type(i) == str for i in list):
                l = [Gtk.StringObject.new(i) for i in list]
            elif issubclass(self.item_class, ListObject):
                l = [self.new_item(i) if isinstance(i, dict) else i for i in list]
            elif all(isinstance(i, GObject.Object) for i in list):
                l = list
            else:
                l = [self.new_item(**dict((a.replace(" ", "_").lower(), b) for a, b in i.items())) for i in list]
            self.replace([i for i in self] + l)

    def remove(self, a):
        if not isinstance(a, int):
            a = self.index(a)
        if isinstance(a, int):
            if len(self) > a: Gio.ListStore.remove(self, a)
        if self.static: self.do_dict()

    def replace(self, l=None):
        if not l:
            l = []
        if issubclass(self.item_class, ListObject):
            l = [self.new_item(i) if isinstance(i, dict) else i for i in l]
        elif self.item_class == Gtk.StringObject and all(type(i) == str for i in l):
            l = [Gtk.StringObject.new(i) for i in l]
        if [i for i in self] == l: return
        self.splice(0, len(self), l)
        if self.static: self.do_dict()

class Layout(Object, GObject.Object):
    content = GObject.Property(type=Gtk.Widget)
    name = GObject.Property(type=str)

class LayoutSlot(Bin):
    id = GObject.Property(type=str)
    def __init__(self, id="", **kwargs):
        super().__init__(id=id, **kwargs)
        for i in ("root", "parent"): self.connect(f"notify::{i}", self.__class__.parent_changed)

    @classmethod
    def new(cls, id): return cls(id)

    def get_slot_id(self): return self.id

    @staticmethod
    def parent_changed(self, *_):
        layout_view = self.get_ancestor(MultiLayoutView)
        if not layout_view: return self.set_child(None)
        if not self in layout_view.slots: layout_view.slots.append(self)
        layout_view.sync_slots()

class MultiLayoutView(Bin):
    @GObject.Property(type=Layout)
    def layout(self): return getattr(self, "_layout", None)

    @layout.setter
    def layout(self, value):
        self._layout = value
        while self.get_first_child(): self.get_first_child().unparent()
        if self.layout: self.layout.content.set_parent(self)
        self.sync_slots()

    layout_name = GObject.Property(type=str)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.layouts = []
        self.children = {}
        self.slots = []
        self.bind_property("layout", self, "layout-name", SYNC_BIND, self.__class__.layout_from, self.__class__.layout_to)
        self.sync_slots()

    def sync_slots(self):
        for i in self.slots:
            if not self.layout or not i.is_ancestor(self.layout.content):
                i.set_child(None)
                continue
            child = self.children.get(i.id, None)
            if i.child != child:
                if child: child.unparent()
                i.set_child(child)

    @staticmethod
    def layout_from(b, v): return v.name if v else ""

    @staticmethod
    def layout_to(b, v): return next((i for i in b.get_property("source").layouts if i.name == v), None)

    @classmethod
    def new(cls, **kwargs): return cls(**kwargs)

    def add_layout(self, layout):
        self.layouts.append(layout)
        if not self.layout:
            self.layout = layout
    def remove_layout(self, layout): self.layouts.remove_layout(layout)
    def get_child(self, id): return self.children.get(id, None)
    def set_child(self, id, widget):
        self.children[id] = widget
    def get_layout_by_name(self, name): return next((i for i in self.layouts if i.name == name), None)

class ToolbarView(Object, Gtk.Widget):
    @GObject.Property(type=Gtk.Widget)
    def content(self): return self._child

    @content.setter
    def content(self, value):
        if self._child == value: return
        if self._child: self._child.unparent()
        self._child = value
        if value: value.set_parent(self)
        self.queue_resize()

    top_bar = GObject.Property(type=Gtk.Box)
    bottom_bar = GObject.Property(type=Gtk.Box)
    reveal_top_bars = GObject.Property(type=bool, default=True)
    reveal_bottom_bars = GObject.Property(type=bool, default=True)
    extend_content_to_top_edge = GObject.Property(type=bool, default=False)
    extend_content_to_bottom_edge = GObject.Property(type=bool, default=False)

    def __init__(self, content=None, **kwargs):
        kwargs.setdefault("vexpand", True)
        kwargs.setdefault("css_name", "toolbarview")
        kwargs.setdefault("overflow", Gtk.Overflow.HIDDEN)
        super().__init__(**kwargs)
        self._child = None
        self._top_revealer = None
        self._bottom_revealer = None
        if content: self.content = content
        for i in ("top", "bottom"):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["collapse-spacing"])
            setattr(self, f"{i}_bar", box)
            setattr(self, f"add_{i}_bar", box.append)
            r = Gtk.Revealer(child=box, css_classes=[i + "-bar"], transition_type=getattr(Gtk.RevealerTransitionType, f"SLIDE_{'DOWN' if i == 'top' else 'UP'}"), valign=Gtk.Align.START if i == "top" else Gtk.Align.END)
            box.set_valign(r.get_valign())
            r.set_can_target(True)
            setattr(self, f"_{i}_revealer", r)
            self.bind_property(f"reveal-{i}-bars", r, "reveal-child", GObject.BindingFlags.SYNC_CREATE)
            r.connect("notify::child-revealed", queue_resize)
            r.connect("notify::reveal-child", queue_resize)
            r.set_parent(self)
        for i in ("reveal_top_bars", "reveal_bottom_bars", "extend_content_to_top_edge", "extend_content_to_bottom_edge"): self.connect(f"notify::{i.replace('_', '-')}", queue_resize)

    def measure_bar(self, bar, orientation, for_size):
        if not bar: return 0, 0, -1, -1
        minimum, natural, min_baseline, nat_baseline = bar.measure(orientation, for_size)
        requested = bar.get_size_request()[1 if orientation == Gtk.Orientation.VERTICAL else 0]
        return max(minimum, requested), max(natural, requested), min_baseline, nat_baseline

    def do_measure(self, orientation, for_size):
        content = self.content
        top = self._top_revealer
        bottom = self._bottom_revealer
        if orientation == Gtk.Orientation.HORIZONTAL:
            sizes = [i.measure(orientation, for_size) for i in (content, top, bottom) if i]
            return max((i[0] for i in sizes), default=0), max((i[1] for i in sizes), default=0), -1, -1
        cs = content.measure(orientation, for_size) if content else (0, 0, -1, -1)
        ts = self.measure_bar(top, orientation, for_size)
        bs = self.measure_bar(bottom, orientation, for_size)
        minimum = cs[0] + (0 if self.extend_content_to_top_edge else ts[0]) + (0 if self.extend_content_to_bottom_edge else bs[0])
        natural = cs[1] + (0 if self.extend_content_to_top_edge else ts[1]) + (0 if self.extend_content_to_bottom_edge else bs[1])
        return minimum, natural, -1, -1

    def do_size_allocate(self, width, height, baseline):
        content = self.content
        top = self._top_revealer
        bottom = self._bottom_revealer
        th = self.measure_bar(top, Gtk.Orientation.VERTICAL, width)[1] if top else 0
        bh = self.measure_bar(bottom, Gtk.Orientation.VERTICAL, width)[1] if bottom else 0
        y = 0 if self.extend_content_to_top_edge else th
        h = height - (0 if self.extend_content_to_top_edge else th) - (0 if self.extend_content_to_bottom_edge else bh)
        if content: content.allocate(width, max(0, h), baseline, Gsk.Transform.new().translate(Graphene.Point().init(0, y)))
        if top: top.allocate(width, th, -1, Gsk.Transform.new())
        if bottom: bottom.allocate(width, bh, -1, Gsk.Transform.new().translate(Graphene.Point().init(0, height - bh)))

    def do_snapshot(self, snapshot):
        for child in (self.content, self._top_revealer, self._bottom_revealer):
            if child: self.snapshot_child(child, snapshot)

    def do_dispose(self):
        while self.get_first_child(): self.get_first_child().unparent()
        self._child = None
        self._top_revealer = None
        self._bottom_revealer = None

    def remove(self, v=None):
        if not v: return
        if v == self.content:
            self.content = None
            return
        v.unparent()
        self.queue_resize()

    def get_top_bars(self): return list(self.top_bar)
    def get_bottom_bars(self): return list(self.bottom_bar)

class ToolbarFullscreen(ToolbarView):
    def __init__(self, default=False, **kwargs):
        super().__init__(**kwargs)
        self.connect("notify::root", self.__class__.root_changed)
        self.fullscreen = default
        self.contains_pointer = False
        for i in (self.top_bar, self.bottom_bar):
            i = i.get_parent()
            i.connect("notify::reveal-child", self.__class__.reveal_child_changed)
            i.connect("notify::child-revealed", self.__class__.child_revealed_changed)
            i.set_property("height-request", 1)
            e = Gtk.EventControllerMotion(propagation_limit=Gtk.PropagationLimit.NONE, propagation_phase=Gtk.PropagationPhase.CAPTURE)
            e.connect("notify::contains-pointer", self.__class__.revealer_contains)
            i.add_controller(e)
        if default: self.fu()
        else: self.un()
        Task.invoke(self.__class__.root_changed, self)

    @staticmethod
    def reveal_child_changed(w, *_):
        if w.get_reveal_child(): w.add_css_class("active")

    @staticmethod
    def child_revealed_changed(w, *_):
        if not w.get_child_revealed(): w.remove_css_class("active")

    @staticmethod
    def root_changed(w, p=None):
        if getattr(w, "_root", None): w._root.disconnect(w.root_connect)
        w._root = w.get_root()
        if w._root:
            w.root_connect = w._root.connect("notify::focus-widget", ToolbarFullscreen.focus_changed, w)

    @staticmethod
    def focus_changed(w, p, toolbar):
        if toolbar.contains_pointer or not toolbar.fullscreen or not toolbar.get_mapped(): return
        f = w.get_focus()
        c = toolbar.get_content()
        v = f and f.is_ancestor(toolbar) and not (c and (f == c or f.is_ancestor(c)))
        toolbar.set_properties(reveal_top_bars=v, reveal_bottom_bars=v)

    @staticmethod
    def revealer_contains(e, p=None):
        r = e.get_widget()
        if not r.get_root() or not "toolbar-fullscreen" in r.get_root().get_css_classes() or not r.get_child().get_first_child(): return
        t = r.get_ancestor(ToolbarView)
        t.contains_pointer = v = e.get_property("contains-pointer")
        if not v and t.get_root().get_focus():
            v = t.get_root().get_focus().is_ancestor(r)
        t.set_properties(reveal_top_bars=v, reveal_bottom_bars=v)

    def fu(self):
        self.fullscreen = True
        self.set_properties(extend_content_to_bottom_edge=True, extend_content_to_top_edge=True, reveal_top_bars=False, reveal_bottom_bars=False)
        for i in (self.top_bar, self.bottom_bar):
            i.set_visible(False)
            i.get_parent().add_css_class("dark-blur-background")
            GLib.timeout_add(250, i.set_visible, True)
        if self.get_root(): self.get_root().add_css_class("toolbar-fullscreen")

    def un(self):
        self.fullscreen = False
        for i in (self.top_bar, self.bottom_bar): i.get_parent().remove_css_class("dark-blur-background")
        if self.get_root(): self.get_root().remove_css_class("toolbar-fullscreen")
        self.set_properties(extend_content_to_bottom_edge=False, extend_content_to_top_edge=False, reveal_top_bars=True, reveal_bottom_bars=True)

class Stack(Object, Gtk.Stack):
    def add_titled_with_icon(self, child, name, title, icon):
        page = self.add_titled(child, name, title)
        page.set_property("icon-name", icon)
        return page

    def get_visible_page(self):
        child = self.get_visible_child()
        if child: return self.get_page(child)

class NavigationView(Stack):
    def __init__(self, **kwargs):
        kwargs.setdefault("interpolate_size", True)
        kwargs.setdefault("transition_type", Gtk.StackTransitionType.OVER_LEFT_RIGHT)
        super().__init__(**kwargs)

    def add(self, child=None, title=None, name=None): return self.add_titled(child, name or title, title or name)

    def push(self, child=None, title=None, name=None):
        page = self.add_titled(child, name or title, title or name)
        page.is_push = True
        self.set_visible_child(child)
        return page

    def pop(self):
        child = self.get_visible_child()
        self.set_visible_child(self.get_first_child())
        if getattr(self.get_page(child), "is_push", False): self.remove(child)

class OverlaySplitView(Gtk.Overlay):
    sidebar = GObject.Property(type=Gtk.Widget)
    content = GObject.Property(type=Gtk.Widget)
    collapsed = GObject.Property(type=bool, default=False)
    show_sidebar = GObject.Property(type=bool, default=True)

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "overlay-split-view")
        super().__init__(**kwargs)
        self.set_child(Gtk.Paned(resize_start_child=False, shrink_end_child=False))
        self.separator = self.get_child().get_first_child()
        self.revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT, halign=Gtk.Align.START)
        self.add_overlay(self.revealer)
        self.bind_property("content", self.get_child(), "end-child", DEFAULT_BIND)
        ListBinding(self, "collapsed", self, "css-classes")
        ListBinding(self, "show-sidebar", self, "css-classes")
        self.connect("notify::collapsed", self.__class__.collapsed_changed)
        for i in ("sidebar", "show-sidebar"): self.connect(f"notify::{i}", self.__class__.do)
        self.do()
        e = Gtk.GestureClick(button=0)
        e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        e.set_propagation_limit(Gtk.PropagationLimit.NONE)
        e.connect("pressed", self.__class__.on_click)
        self.add_controller(e)

    @staticmethod
    def collapsed_changed(self, *_):
        if self.collapsed: self.do()
        else:
            self.show_sidebar = True

    @staticmethod
    def on_click(e, n, x, y):
        self = e.get_widget()
        if not self.collapsed and self.show_sidebar: return
        w = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if not self.sidebar or (w and not w.is_ancestor(self.sidebar)):
            self.show_sidebar = False
            return True

    def do(self, *_):
        if not self.sidebar:
            self.revealer.set_child(None)
            self.revealer.set_reveal_child(False)
            self.get_child().set_start_child(None)
            self.get_child().set_position(0)
            self.separator.set_visible(False)
            if self.content: self.content.set_sensitive(True)
            return
        if self.collapsed:
            if self.sidebar.get_parent() != self.revealer:
                self.get_child().set_start_child(None)
                self.revealer.set_child(self.sidebar)
            self.revealer.set_property("width-request", 300 if self.show_sidebar else 0)
            self.revealer.set_reveal_child(self.show_sidebar)
            if self.content: self.content.set_sensitive(not self.show_sidebar)
            self.separator.set_visible(False)
        else:
            if self.content: self.content.set_sensitive(True)
            if self.sidebar.get_parent() != self.get_child():
                self.revealer.set_child(None)
                self.revealer.set_property("width-request", 0)
                self.get_child().set_start_child(self.sidebar)
            v = min(max(220, self.sidebar.get_preferred_size()[1].width), 300) if self.show_sidebar else 0
            if self.get_mapped(): TimedAnimation(widget=self.get_child(), value_from=self.get_child().get_position(), value_to=v, duration=200, target=self.get_child().set_position).play()
            else: self.get_child().set_position(v)
            self.separator.set_visible(self.show_sidebar)

class HeaderBar(Object, Gtk.WindowHandle):
    decoration_layout = GObject.Property(type=str)

    @GObject.Property(type=bool, default=True)
    def show_title_buttons(self): return getattr(self, "_show_title_buttons", True)

    @show_title_buttons.setter
    def show_title_buttons(self, value):
        self._show_title_buttons = value
        for i in ("START", "END"):
            b = getattr(self, i.lower())
            if self.show_title_buttons:
                w = Gtk.WindowControls()
                w.set_side(getattr(Gtk.PackType, i))
                b.append(w)
                self.bind_property("decoration-layout", w, "decoration-layout", DEFAULT_BIND)
                self.bind_property("use-native-controls", w, "use-native-controls", DEFAULT_BIND)
                w.bind_property("empty", w, "visible", DEFAULT_BIND)
            else:
                for it in b:
                    if isinstance(i, Gtk.WindowControls): i.unparent()

    use_native_controls = GObject.Property(type=bool, default=False)
    title_widget = GObject.Property(type=Gtk.Widget)

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "headerbar")
        kwargs.setdefault("child", Gtk.CenterBox(valign=Gtk.Align.CENTER))
        self.start = Gtk.Box(valign=Gtk.Align.CENTER)
        self.end = Gtk.Box(valign=Gtk.Align.CENTER)
        super().__init__(**kwargs)
        self.get_child().set_properties(start_widget=self.start, end_widget=self.end)
        self.bind_property("title-widget", self.get_child(), "center-widget", DEFAULT_BIND)
        for i in ("root", "parent", "title-widget"): self.connect(f"notify::{i}", self.__class__.sync_title)

    def pack_start(self, v): self.start.append(v)
    def pack_end(self, v): self.end.prepend(v)

    def remove(self, v):
        if v in [i for i in self.start]: self.start.remove(v)
        if v in [i for i in self.end]: self.end.remove(v)

    @staticmethod
    def sync_title(self, *_):
        for i in getattr(self, "binds", []): i.unbind()
        self.binds = []
        if getattr(self, "back_button", None): self.remove(self.back_button)
        if getattr(self, "controls", None): self.remove(self.controls)
        self.back_button = None
        if self.get_ancestor(NavigationView):
            self.back_button = Button(callback=self.__class__.go_back, tooltip_text="Back", icon_name="go-previous")
            self.binds.append(self.get_ancestor(NavigationView).bind_property("visible-child", self.back_button, "visible", DEFAULT_BIND, self.__class__.page_bind))
            self.start.prepend(self.back_button)
        p = self.get_ancestor(NavigationView) or self.get_ancestor(Dialog) or self.get_root()
        if not self.get_title_widget() and p:
            label = self.get_child().get_center_widget()
            if not label:
                label = Title()
                self.get_child().set_center_widget(label)
            if isinstance(p, NavigationView): self.binds.append(p.bind_property("visible-child", label, "label", DEFAULT_BIND, self.__class__.navigation_bind))
            else: self.binds.append(p.bind_property("title", label, "label", DEFAULT_BIND))

    @staticmethod
    def go_back(b): b.get_ancestor(NavigationView).pop()

    @staticmethod
    def navigation_bind(b, v):
        page = b.get_property("source").get_page(v) if v else None
        if page: return page.get_title() or page.get_name()

    @staticmethod
    def page_bind(b, v):
        first = b.get_property("source").get_first_child()
        return not (first and b.get_property("target").is_ancestor(first)) and v != first

class StatusPage(Object, Gtk.Box):
    icon_name = GObject.Property(type=str)
    title = GObject.Property(type=str)
    description = GObject.Property(type=str)

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "status-page")
        super().__init__(vexpand=True, valign=Gtk.Align.CENTER, orientation=Gtk.Orientation.VERTICAL, **kwargs)
        image = Gtk.Image()
        image.add_css_class("icon")
        self.bind_property("icon-name", image, "icon-name", DEFAULT_BIND)
        image.bind_property("icon-name", image, "visible", DEFAULT_BIND, bool_bind)
        self.append(image)
        for i in ("title", "description"):
            it = Title(css_classes=["title-1" if i == "title" else i])
            self.bind_property(i, it, "label", DEFAULT_BIND)
            it.bind_property("label", it, "visible", DEFAULT_BIND, bool_bind)
            self.append(it)

class Spinner(Gtk.Image):
    icon = "process-working-symbolic"
    def __init__(self, **kwargs):
        kwargs.setdefault("hexpand", True)
        kwargs.setdefault("vexpand", True)
        super().__init__(**kwargs)
        self.set_from_icon_name(self.__class__.icon)
        self.add_css_class("spinner")

    @staticmethod
    def is_bind(b, v): return v == Spinner.paintable

    @classproperty
    def paintable(cls):
        if hasattr(cls, "_paintable"): return cls._paintable
        i = Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).lookup_icon(cls.icon, None, -1, 1, Gtk.TextDirection.NONE, Gtk.IconLookupFlags.FORCE_SYMBOLIC)
        if i and i.get_file():
            cls._paintable = Gtk.IconPaintable.new_for_file(i.get_file(), 1, 1)
        return cls._paintable

class Clamp(Bin):
    maximum_size = GObject.Property(type=int, default=600)
    orientation = GObject.Property(type=Gtk.Orientation, default=Gtk.Orientation.HORIZONTAL)

    def __init__(self, child=None, **kwargs):
        kwargs.setdefault("css_name", "clamp")
        Gtk.Widget.__init__(self, **kwargs)
        self.connect("notify::maximum-size", queue_resize)
        self.connect("notify::orientation", queue_resize)
        self.child = child

    def do_measure(self, orientation, for_size):
        if not self.child: return 0, 0, -1, -1
        minimum, natural, min_baseline, nat_baseline = self.child.measure(self.orientation, for_size)
        minimum, natural = min(minimum, self.maximum_size), min(natural, self.maximum_size)
        if orientation == self.orientation: return minimum, natural, min_baseline, nat_baseline
        else: return self.child.measure(orientation, natural)

    def do_size_allocate(self, width, height, baseline):
        child = self.child
        if not child: return
        if self.orientation == Gtk.Orientation.HORIZONTAL:
            w = min(width, self.maximum_size)
            _, natural, _, _ = child.measure(Gtk.Orientation.VERTICAL, w)
            h = height if child.get_vexpand() or child.get_valign() == Gtk.Align.FILL else min(height, natural)
            x = (width - w) // 2
            y = (height - h) // 2 if child.get_valign() == Gtk.Align.CENTER else height - h if child.get_valign() == Gtk.Align.END else 0
        else:
            h = min(height, self.maximum_size)
            _, natural, _, _ = child.measure(Gtk.Orientation.HORIZONTAL, h)
            w = width if child.get_hexpand() or child.get_halign() == Gtk.Align.FILL else min(width, natural)
            x = (width - w) // 2 if child.get_halign() == Gtk.Align.CENTER else width - w if child.get_halign() == Gtk.Align.END else 0
            y = (height - h) // 2
        child.allocate(w, h, baseline, Gsk.Transform.new().translate(Graphene.Point().init(x, y)))

class ListBinding:
    def __new__(cls, source, source_prop, target, target_prop, item="", convert=None):
        if item:
            def bind(b, v):
                if convert != None:
                    v = convert(b, v)
                list = b.get_property("target").get_property(b.get_property("target-property"))
                if v and not item in list: list.append(item)
                elif not v and item in list: list.remove(item)
                return list
        else:
            def bind(b, v):
                if convert != None:
                    v = convert(b, v)
                list = b.get_property("target").get_property(b.get_property("target-property"))
                if isinstance(v, str):
                    last = getattr(b, "last_added", None)
                    if last != None: list.remove(last)
                    b.last_added = v
                    if not b.last_added in list: list.append(b.last_added)
                    elif b.last_added in list: list.remove(b.last_added)
                else:
                    if v and not source_prop in list: list.append(source_prop)
                    elif not v and source_prop in list: list.remove(source_prop)
                return list
        return source.bind_property(source_prop, target, target_prop, DEFAULT_BIND, bind)

class Title(Gtk.Label):
    def __init__(self, ellipsize=False, **kwargs):
        if ellipsize == True:
            kwargs.setdefault("halign", Gtk.Align.START)
            kwargs.setdefault("ellipsize", Pango.EllipsizeMode.END)
            kwargs.setdefault("justify", Gtk.Justification.LEFT)
            kwargs.setdefault("xalign", 0)
            kwargs.setdefault("max_width_chars", 60)
            kwargs.setdefault("single_line_mode", True)
        else:
            if not type(ellipsize) == bool: kwargs.setdefault("ellipsize", ellipsize)
            kwargs.setdefault("justify", Gtk.Justification.CENTER)
            kwargs.setdefault("wrap", True)
            kwargs.setdefault("wrap_mode", Pango.WrapMode.WORD_CHAR)
            kwargs.setdefault("halign", Gtk.Align.CENTER)
            kwargs.setdefault("css_classes", ["heading"])
            kwargs.setdefault("hexpand", True)
            kwargs.setdefault("natural_wrap_mode", Gtk.NaturalWrapMode.WORD)
        super().__init__(**kwargs)
        if ellipsize == True: self.bind_property("label", self, "tooltip-text", DEFAULT_BIND, self.__class__.ellipsize_bind)

    @staticmethod
    def ellipsize_bind(b, v):
        self = b.get_property("source")
        return (GLib.markup_escape_text(v) if self.get_use_markup() else v) if v and len(v) > self.get_max_width_chars() else ""

class ToastOverlay(Gtk.Overlay):
    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "toast-overlay")
        super().__init__(**kwargs)

    def add_toast(self, toast):
        for i in self:
            if isinstance(i, Toast): i.set_reveal_child(False)
        if not toast.get_parent(): self.add_overlay(toast)
        toast.set_transition_duration(250)
        toast.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        toast.set_reveal_child(True)
        if toast.timeout: GLib.timeout_add(toast.timeout * 1000, toast.dismiss)

class Toast(Gtk.Revealer):
    timeout = GObject.Property(type=int, default=5)
    title = GObject.Property(type=str)

    @GObject.Signal
    def dismissed(self):
        self.set_transition_duration(150)
        self.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.set_reveal_child(False)
        GLib.timeout_add(300, self.finish)

    def finish(self):
        parent = self.get_parent()
        self.unparent()
        if parent:
            toast = next(reversed([i for i in parent if isinstance(i, Toast)]), None)
            if toast:
                toast.set_transition_duration(50)
                toast.set_reveal_child(True)

    def __init__(self, title="", message=None, add=True, **kwargs):
        title = str(title)
        if message: print(message)
        if Log.toast: print("Toast:", title)
        box = Gtk.Box(css_name="toast")
        l = Title(css_classes=["heading"])
        box.append(Bin(halign=Gtk.Align.START, child=l))
        kwargs.setdefault("valign", Gtk.Align.END)
        kwargs.setdefault("halign", Gtk.Align.CENTER)
        super().__init__(child=box, title=title, **kwargs)
        self.bind_property("title", l, "label", DEFAULT_BIND)
        box.append(Button(valign=Gtk.Align.CENTER, callback=self.__class__.dismiss, tooltip_text="Dismiss", icon_name="window-close", css_classes=["circular", "flat"]))
        if add:
            t = Window.get_presentable() or next(iter(Window.get_all()), None)
            if t: t.add_toast(self)

    def dismiss(b):
        self = b if isinstance(b, Toast) else b.get_ancestor(Toast)
        if self: self.emit("dismissed")

class DialogOverlay(Gtk.Overlay):
    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "dialog-overlay")
        super().__init__(**kwargs)

    def get_dialogs(self): return [i for i in self if isinstance(i, Dialog)]

    def remove(self, dialog):
        self.remove_overlay(dialog)
        child = self.get_child()
        if child:
            l = [i for i in self.get_dialogs() if i != dialog]
            child.set_sensitive(not bool(l))

    def add(self, dialog):
        self.add_overlay(dialog)
        child = self.get_child()
        if child: child.set_sensitive(False)

class WindowContent(BreakpointBin):
    content = GObject.Property(type=Gtk.Widget)

    def __init__(self, child=None, **kwargs):
        dialog_overlay = DialogOverlay()
        toast_overlay = ToastOverlay(child=dialog_overlay)
        kwargs.setdefault("css_name", "window-content")
        super().__init__(child=toast_overlay, **kwargs)
        if child: self.content = child
        self.bind_property("content", dialog_overlay, "child", SYNC_BIND)
        self.add_toast = toast_overlay.add_toast
        self.get_dialogs = dialog_overlay.get_dialogs
        self.add_dialog = dialog_overlay.add
        self.remove_dialog = dialog_overlay.remove

class Dialog(Object, Gtk.Widget):
    content_height = GObject.Property(type=int, default=-1)
    content_width = GObject.Property(type=int, default=-1)
    title = GObject.Property(type=str)

    @GObject.Signal
    def closed(self): return

    def __init__(self, content=None, **kwargs):
        kwargs.setdefault("css_name", "dialog")
        kwargs.setdefault("hexpand", True)
        kwargs.setdefault("vexpand", True)
        kwargs.setdefault("focusable", True)
        Gtk.Widget.__init__(self, **kwargs)
        e = Gtk.EventControllerKey()
        e.connect("key-released", self.__class__._on_key_released)
        self.add_controller(e)
        e = Gtk.GestureClick(button=0)
        e.connect("released", self.__class__._on_click)
        self.add_controller(e)
        self.connect("notify::parent", self.on_parent_changed)
        self.content = content

    @staticmethod
    def _on_key_released(e, v, kc, s):
        self = e.get_widget()
        if v == Gdk.KEY_Escape: self.close()

    @staticmethod
    def _on_click(e, n, x, y):
        self = e.get_widget()
        if not isinstance(self.get_parent(), DialogOverlay): return
        w = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if w == self:
            self.close()
            return True

    @GObject.Property(type=Gtk.Widget)
    def content(self): return getattr(self, "_content", None)

    @content.setter
    def content(self, value):
        if getattr(self, "_content", None) == value: return
        if getattr(self, "_content", None): self._content.unparent()
        self._content = value
        if value: value.set_parent(self)
        self.queue_resize()

    def on_parent_changed(self, widget, pspec):
        if isinstance(self.get_parent(), DialogOverlay):
            self._animation_closing = False
            self.animate()

    def do_measure(self, orientation, for_size):
        if not self.content: return 0, 0, -1, -1
        minimum, natural, min_baseline, nat_baseline = self.content.measure(orientation, for_size)
        size = self.content_width if orientation == Gtk.Orientation.HORIZONTAL else self.content_height
        if size > 0:
            minimum = min(minimum, size)
            natural = size
        return minimum, natural, min_baseline, nat_baseline

    def do_size_allocate(self, width, height, baseline):
        if not self.content: return
        compact = width < 380
        child_width = min(width, self.content_width) if self.content_width > 0 else min(width, self.content.measure(Gtk.Orientation.HORIZONTAL, -1)[1])
        _, natural_height, _, _ = self.content.measure(Gtk.Orientation.VERTICAL, child_width)
        child_height = min(height, self.content_height) if self.content_height > 0 else min(height, natural_height)
        x = (width - child_width) // 2
        y = height - child_height if compact else (height - child_height) // 2
        self._content_x = x
        self._content_y = y
        self._content_width = child_width
        self._content_height = child_height
        transform = Gsk.Transform().translate(Graphene.Point().init(x, y))
        self.content.allocate(child_width, child_height, baseline, transform)

    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        animation = getattr(self, "_animation", 1.0)
        scale = 0.85 + 0.15 * animation
        snapshot.push_opacity(animation)
        snapshot.render_background(self.get_style_context(), 0, 0, width, height)
        snapshot.pop()
        if not self.content: return
        cx = self._content_x + self._content_width / 2
        cy = self._content_y + self._content_height / 2
        snapshot.save()
        snapshot.translate(Graphene.Point().init(cx, cy))
        snapshot.scale(scale, scale)
        snapshot.translate(Graphene.Point().init(-cx, -cy))
        snapshot.push_opacity(animation)
        self.snapshot_child(self.content, snapshot)
        snapshot.pop()
        snapshot.restore()

    def animate(self, closing=False):
        self._animation_closing = closing
        self._animation_start = None
        if getattr(self, "_animation_tick", None): self.remove_tick_callback(self._animation_tick)
        self._animation_tick = self.add_tick_callback(self.do_tick)
        self.queue_draw()

    def do_tick(self, widget, frame_clock):
        if getattr(self, "_animation_start", None) == None: self._animation_start = frame_clock.get_frame_time()
        elapsed = (frame_clock.get_frame_time() - self._animation_start) / 1000
        t = min(elapsed / (150 if self._animation_closing else 300), 1.0)
        progress = 1 - (1 - t) ** 3
        self._animation = 1 - progress if self._animation_closing else progress
        self.queue_draw()
        if t >= 1:
            self._animation_tick = None
            if self._animation_closing: self.unparent()
            return False
        return True

    def unparent(self):
        if isinstance(self.get_parent(), DialogOverlay): self.get_parent().remove(self)
        elif self.get_parent():
            self.get_root().close()
            Gtk.Widget.unparent(self)

    def do_dispose(self):
        if self.content:
            self.content.unparent()
            self._content = None

    def present(self, root=None):
        self.presenting = True
        self._animation_closing = False
        if root:
            if self.get_root() == root:
                self.presenting = False
                return root.present()
            self.close()
            root.add_dialog(self)
        else:
            self.close()
            Gtk.Window(default_width=self.content_width, default_height=self.content_height, titlebar=Bin(visible=False), child=self).present()
        self.grab_focus()
        if self.content: self.child_focus(Gtk.DirectionType.DOWN)
        self.presenting = False

    def close(self):
        if getattr(self, "_animation_closing", False): return
        if isinstance(self.get_parent(), DialogOverlay):
            self.animate(closing=True)
            if not getattr(self, "presenting", False): self.emit("closed")
            return
        self.unparent()
        if not getattr(self, "presenting", False): self.emit("closed")

    def get_all():
        l = set()
        for i in Gtk.Window.list_toplevels():
            if isinstance(i, Window):
                for it in i.get_dialogs(): l.add(it)
            elif isinstance(i.get_child(), Dialog): l.add(i.get_child())
        return list(l)

class Window(Object, Gtk.ApplicationWindow):
    @classproperty
    def current(cls, *_): return next((i for i in Gtk.Window.list_toplevels() if isinstance(i, cls)), None)

    @classmethod
    def get_all(cls): return [i for i in Gtk.Window.list_toplevels() if isinstance(i, cls)]

    @staticmethod
    def get_presentable():
        for i in reversed(Gtk.Window.list_toplevels()):
            if not isinstance(i, Window) or hasattr(i, "popup_dialog") or not i.get_visible() or not i.get_surface() or not i.get_css_name() == "window": continue
            return i

    content = GObject.Property(type=Gtk.Widget)

    def controller_init(self, widget=None):
        widget = widget or (self if hasattr(self, "add_controller") else None)
        if not widget: return
        if hasattr(self.__class__, "on_click"):
            for e in (Gtk.GestureClick(button=0), Gtk.GestureLongPress(button=0)):
                e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
                e.set_propagation_limit(Gtk.PropagationLimit.NONE)
                e.connect("pressed", self.__class__.on_click, "pressed")
                if isinstance(e, Gtk.GestureClick): e.connect("released", self.__class__.on_click, "released")
                widget.add_controller(e)
        if hasattr(self.__class__, "on_scroll"):
            e = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE)
            e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            e.connect("scroll", self.__class__.on_scroll)
            widget.add_controller(e)
        s = ("drag-update", "drag-begin", "drag-end")
        if any((hasattr(self.__class__, "on_gesture_drag_" + i.replace("-", "_")) for i in s)):
            e = Gtk.GestureDrag(button=0)
            for i in s:
                n = "on_gesture_drag_" + i.replace("-", "_")
                if hasattr(self.__class__, n): e.connect(i, getattr(self.__class__, n))
            widget.add_controller(e)
        s = ("prepare", "drag-begin", "drag-end")
        if any((hasattr(self.__class__, "on_drag_source_" + i.replace("-", "_")) for i in s)):
            e = Gtk.DragSource(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            e.set_propagation_limit(Gtk.PropagationLimit.NONE)
            e.set_actions(self.__class__.drag_actions if hasattr(self.__class__, "drag_actions") else Gdk.DragAction.COPY)
            for i in s:
                n = "on_drag_source_" + i.replace("-", "_")
                if hasattr(self.__class__, n): e.connect(i, getattr(self.__class__, n))
            widget.add_controller(e)
        s = ("drop", "enter", "leave", "motion")
        if any((hasattr(self.__class__, "on_drop_target_" + i) for i in s)):
            e = Gtk.DropTarget(preload=True)
            e.set_propagation_limit(Gtk.PropagationLimit.NONE)
            e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            e.set_actions(self.__class__.drop_actions if hasattr(self.__class__, "drop_actions") else Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
            if hasattr(self.__class__, "drop_target_gtypes"): e.set_gtypes(self.__class__.drop_target_gtypes)
            for i in s:
                n = "on_drop_target_" + i
                if hasattr(self.__class__, n): e.connect(i, getattr(self.__class__, n))
            widget.add_controller(e)

        s = ("enter", "leave", "motion")
        if any((hasattr(self.__class__, "on_event_" + i) for i in s)):
            e = Gtk.EventControllerMotion()
            if isinstance(self, Gtk.Root):
                e.set_propagation_limit(Gtk.PropagationLimit.NONE)
                e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            for i in s:
                n = "on_event_" + i
                if hasattr(self.__class__, n): e.connect(i, getattr(self.__class__, n))
            widget.add_controller(e)
        if hasattr(self.__class__, "on_key_released") or hasattr(self.__class__, "on_key_pressed"):
            e = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
            if hasattr(self.__class__, "on_key_released"): e.connect("key-released", self.__class__.on_key_released)
            if hasattr(self.__class__, "on_key_pressed"): e.connect("key-pressed", self.__class__.on_key_pressed)
            widget.add_controller(e)
        if hasattr(self.__class__, "on_map"): widget.connect("map", self.__class__.on_map)

    def dialog_close(self):
        if getattr(getattr(self, "popup_dialog", None), "doing", False): return
        d = self.get_visible_dialog()
        if d:
            d.close()
            return True

    def __init__(self, child=None, **kwargs):
        kwargs.setdefault("content", child)
        kwargs.setdefault("application", App.default)
        kwargs.setdefault("title", App.default.about.get_application_name() if App.default and App.default.about else App.default.get_application_id().rsplit(".", 1)[-1] if App.default else self.__class__.__name__)
        kwargs.setdefault("css_name", "window")
        kwargs.setdefault("height_request", 1)
        kwargs.setdefault("width_request", 1)
        kwargs.setdefault("default_width", 100)
        kwargs.setdefault("default_height", 100)
        super().__init__(child=WindowContent(), **kwargs)
        self.connect("close-request", self.__class__.dialog_close)
        self.set_titlebar(Bin(visible=False))
        for i in ("toast", "setter", "callback"): setattr(self, f"add_{i}", getattr(self.get_property("child"), f"add_{i}"))
        self.bind_property("content", self.get_property("child"), "content", SYNC_BIND)
        self.add_dialog = self.get_property("child").add_dialog
        self.get_dialogs = self.get_property("child").get_dialogs
        self.get_child = self.get_content
        self.set_child = self.set_content
        if self.get_application():
            app = "".join([("-" + i) if i.isupper() else i for i in self.get_application().get_application_id().rsplit(".", 1)[-1]])
            app = app.lower().strip("-")
            self.add_css_class(app + "-window")
        self.add_css_class(self.__class__.__name__.lower())
        self.__class__.controller_init(self)

    def get_visible_dialog(self): return next(reversed(self.get_dialogs()), None)

    def remove_small(self): self.remove_css_class("small")
    def add_small(self): self.add_css_class("small")

    def add_actions(self, *actions):
        for i in actions:
            name, callback, accels = i[0], i[1], i[2] if len(i) == 3 else ""
            self.add_action(Gio.SimpleAction.new(name, None))
            if accels != "" and self.get_application(): self.get_application().set_accels_for_action(f"win.{name}", accels.split(" "))
            if callback: self.lookup_action(name).connect("activate", callback, self)

    def add_stateful_actions(self, *actions):
        for i in actions:
            name, state, parameter, callback, accels = i[0], i[1], i[2] if len(i) > 2 else None, i[3] if len(i) > 3 else "", i[4] if len(i) > 4 else ""
            self.add_action(Gio.SimpleAction.new_stateful(name, parameter, state))
            if accels != "" and self.get_application(): self.get_application().set_accels_for_action(f"win.{name}", accels.split(" "))
            if callback: self.lookup_action(name).connect("notify::state", callback, self)

    def get_widget_at_popover(self, popover=None, x=0, y=0):
        if not popover: return
        s = popover.get_first_child().get_first_child()
        p = self.compute_point(s, Graphene.Point.init(Graphene.Point(), x, y))[-1]
        if p and s.get_width() >= p.x >= 0 and s.get_height() >= p.y >= 0: return s.pick(p.x, p.y, Gtk.PickFlags.DEFAULT)

    def show_popover_at_widget(self, popover=None, widget=None, x=0, y=0):
        if not popover or not widget: return
        if popover.get_parent() != widget:
            popover.unparent()
            popover.set_parent(widget)
        popover.present()
        r = Gdk.Rectangle()
        w = max(popover.get_first_child().get_preferred_size()[1].width, popover.get_property("width-request"))
        p = self.compute_point(widget, Graphene.Point.init(Graphene.Point(), min(self.get_width() - 10, x + (min(w, 360) / 2)), y))[-1]
        r.x, r.y = p.x, p.y
        popover.set_pointing_to(r)
        popover.popup()

    def change_fullscreen(self, *_):
        if hasattr(self.__class__, "fullscreen") and hasattr(self.__class__.fullscreen, "nick"):
            a = self.fullscreen
        else:
            a = self.lookup_action("fullscreen") or Gio.Application.get_default().lookup_action("fullscreen")
            if not a: return
            a = a.get_state().unpack()
        if hasattr(self, "wide") and hasattr(self, "narrow"):
            for i in (self.wide, self.narrow):
                if a: i.fu()
                else: i.un()
        elif hasattr(self, "toolbar"):
            if a: self.toolbar.fu()
            else: self.toolbar.un()

    @staticmethod
    def draw_drag_update(e, x, y):
        if e.get_current_button() != 1: return e.reset()
        self = e.get_widget()
        sx, sy = self.drag_start
        self.drag_to = (sx + x, sy + y)
        self.draw.queue_draw()
        e.set_state(Gtk.EventSequenceState.CLAIMED)

    @staticmethod
    def reset_draw(d, w=0, h=0):
        self = d.get_root()
        self.drag_start = (0, 0)
        self.draw.queue_draw()

    @staticmethod
    def click_to_args(*args):
        e = n = x = y = signal = b = s = self = None
        if isinstance(args[0], Gtk.EventController):
            if isinstance(args[0], Gtk.GestureLongPress):
                e, x, y, signal = args
                n = 1
            else:
                e, n, x, y, signal = args
            b = e.get_current_button()
            s = e.get_current_event_state()
            self = e.get_widget().get_root()
        if isinstance(args[0], Window):
            n = 1
            self, x, y, signal, b, s = args
        return self, e, n, x, y, signal, b, s

    def key_to_click(self, v, signal="released", widget=False, mask=None):
        if not hasattr(self, "on_click"): return
        widget = widget or self.get_focus()
        if not widget: return
        bounds = widget.compute_bounds(self)[1]
        x, y = bounds.get_x() + 1, bounds.get_y() + 1
        if v == Gdk.KEY_Menu: self.on_click(self, x, y, signal, 3, mask)
        if v == Gdk.KEY_space: self.on_click(self, x, y, signal, 1, mask)
        if Gdk.ModifierType.SHIFT_MASK in mask and v == Gdk.KEY_Return: self.on_click(self, x, y, signal, 2, mask)

class TabPage(Bin):
    _closing = False
    _parent_page = _image = None
    title = GObject.Property(type=str, default="")
    tooltip = GObject.Property(type=str, default="")
    icon = GObject.Property(type=Gio.Icon)
    loading = GObject.Property(type=bool, default=False)
    keyword = GObject.Property(type=str, default="")
    live_thumbnail = GObject.Property(type=bool, default=False)

    pinned = GObject.Property(type=bool, default=False)
    selected = GObject.Property(type=bool, default=False)

    @GObject.Property(type=GObject.Object)
    def parent_page(self): return self._parent_page

    def __init__(self, child=None, **kwargs):
        kwargs.setdefault("css_name", "tab")
        super().__init__(child=child, **kwargs)
        self.connect("notify::title", self.__class__.title_changed)
        self.connect("notify::tooltip", self.__class__.tooltip_changed)
        self.title_changed()
        self._paintable = Gtk.WidgetPaintable.new(self)

    def title_changed(self, *_):
        if self.tooltip and not getattr(self, "tooltip_default", False): return
        self.tooltip_default = True
        self.changing = True
        self.tooltip = self.title
        self.changing = False

    def tooltip_changed(self, *_):
        if getattr(self, "changing", False): return
        self.tooltip_default = False

    def invalidate_thumbnail(self):
        self._image = None
        if self.get_parent(): self.get_parent().queue_allocate()

class TabView(Stack):
    default_shortcuts = {
        "Next Page": "<primary>Tab <primary>Page_Down",
        "Previous Page": "<primary><shift>Tab <primary>Page_Up",
        "First Page": "<primary>Home",
        "Last Page": "<primary>End",
        "Shift Page Up": "<primary><shift>Page_Up",
        "Shift Page Down": "<primary><shift>Page_Down",
        "Shift Page Home": "<primary><shift>Home",
        "Shift Page End": "<primary><shift>End",
        "Switch to Page 1-9": "<alt>1...9",
        "Switch to Page 10": "<alt>0",
    }

    from weakref import WeakSet
    _views = WeakSet()
    _selected = None
    _live = _transferring = False
    _pinned_count = 0
    menu_model = GObject.Property(type=Gio.MenuModel)
    default_icon = GObject.Property(type=Gio.Icon)

    tab_page_class = GObject.Property(type=object)

    @GObject.Property(type=int)
    def n_pages(self): return self._store.get_n_items()

    @GObject.Property(type=int)
    def n_pinned_pages(self): return self._pinned_count

    @GObject.Property(type=bool, default=False)
    def is_transferring_page(self): return self._transferring

    @GObject.Property(type=TabPage)
    def selected_page(self): return self._selected

    @selected_page.setter
    def selected_page(self, value):
        old = self._selected
        if old == value: return
        if old:
            old._image = old._paintable.get_current_image() if old.get_mapped() else None
            old.selected = False
            old.notify("selected")
        self._selected = value
        if value:
            value.selected = True
            Gtk.Stack.set_visible_child(self, value)
            value.notify("selected")
        self._sync_selection()
        self.queue_allocate()

    @GObject.Signal(name="close-page", flags=GObject.SignalFlags.RUN_LAST, return_type=bool, arg_types=(TabPage,), accumulator=GObject.signal_accumulator_true_handled)
    def _close_page_default(self, page):
        self.close_page_finish(page, not page.pinned)
        return True

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, return_type=GObject.Object, accumulator=GObject.signal_accumulator_first_wins)
    def create_window(self): return None

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, arg_types=(TabPage, int))
    def page_attached(self, page, position): return

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, arg_types=(TabPage, int))
    def page_detached(self, page, position): return

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, arg_types=(TabPage, int))
    def page_reordered(self, page, position): return

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, arg_types=(TabPage,))
    def setup_menu(self, page): return

    @property
    def current(self): return self.get_selected_page()

    def __iter__(self):
        for i in self.get_pages(): yield i

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "tabview")
        kwargs.setdefault("tab_page_class", TabPage)
        super().__init__(**kwargs)
        self._store = Gio.ListStore(item_type=self.tab_page_class)
        if not self.default_icon: self.default_icon = Gio.ThemedIcon.new("tab-icon-missing-symbolic")
        self._selection = Gtk.SingleSelection(model=self._store, autoselect=False, can_unselect=True)
        self._selection.connect("selection-changed", self._selection_changed)
        TabView._views.add(self)

    def handle_shortcut(self, v, s):
        if Gdk.ModifierType.CONTROL_MASK in s and v in (Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Tab, Gdk.KEY_KP_Tab):
            if self.selected_page:
                self.set_selected_page(self.get_nth_page((self._selection.get_selected() + (-1 if Gdk.ModifierType.SHIFT_MASK in s else 1)) % self.n_pages))
                return True
        if Gdk.ModifierType.CONTROL_MASK in s and v in (Gdk.KEY_KP_Page_Up, Gdk.KEY_Page_Up):
            if Gdk.ModifierType.SHIFT_MASK in s: self.reorder_backward(self.get_selected_page())
            else: self.select_previous_page()
            return True
        if Gdk.ModifierType.CONTROL_MASK in s and v in (Gdk.KEY_KP_Page_Down, Gdk.KEY_Page_Down):
            if Gdk.ModifierType.SHIFT_MASK in s: self.reorder_forward(self.get_selected_page())
            else: self.select_next_page()
            return True
        if Gdk.ModifierType.CONTROL_MASK in s and v in (Gdk.KEY_KP_Home, Gdk.KEY_Home):
            if Gdk.ModifierType.SHIFT_MASK in s: self.reorder_first(self.get_selected_page())
            else: self.set_selected_page(self.get_nth_page(0))
            return True
        if Gdk.ModifierType.CONTROL_MASK in s and v in (Gdk.KEY_KP_End, Gdk.KEY_End):
            if Gdk.ModifierType.SHIFT_MASK in s: self.reorder_last(self.get_selected_page())
            else: self.set_selected_page(self.get_nth_page(self.n_pages - 1))
            return True
        if Gdk.ModifierType.ALT_MASK in s:
            name = Gdk.keyval_name(v)
            if name.startswith("KP_"):
                name = name.split("_", 1)[-1]
            if name.isdigit():
                page = self.get_nth_page(10 if name == "0" else (int(name) - 1))
                if page: self.set_selected_page(page)
                return True

    @staticmethod
    def set_transferring(value):
        for view in list(TabView._views):
            if view._transferring == value: continue
            view._transferring = value
            view.notify("is-transferring-page")

    @staticmethod
    def move_page(page, view, index, pinned):
        owner = page.get_parent()
        if owner != view: owner.transfer_page(page, view, view.n_pinned_pages if page.pinned else view.n_pages)
        view.set_page_pinned(page, pinned)
        view.reorder_page(page, index if pinned else view.n_pinned_pages + index)
        view.set_selected_page(page)

    def _selection_changed(self, model, *_):
        if model.get_selected_item(): self.set_selected_page(model.get_selected_item())

    def _sync_selection(self):
        position = self.get_page_position(self._selected) if self._selected else -1
        self._selection.set_selected(position if position >= 0 else Gtk.INVALID_LIST_POSITION)

    def set_selected_page(self, page=None):
        if page != self._selected and (page == None or self.get_page_position(page) >= 0): self.selected_page = page

    def set_visible_child(self, child):
        if isinstance(child, self.tab_page_class): self.set_selected_page(child)
        else: Gtk.Stack.set_visible_child(self, child)

    def get_pages(self): return self._selection
    def get_nth_page(self, position): return self._store.get_item(position)

    def get_page_position(self, page):
        found, position = self._store.find(page) if page else (False, -1)
        return position if found else -1

    def get_page(self, child): return next((page for page in self._store if page.child == child), None)
    def get_visible_page(self): return self._selected

    def _attach(self, page, position):
        if page.pinned: self._pinned_count += 1
        self._store.insert(position, page)
        self.add_child(page)
        self.notify("n-pages")
        if page.pinned: self.notify("n-pinned-pages")
        self.emit("page-attached", page, position)
        if not self._selected: self.set_selected_page(page)

    def _insert(self, child, position, pinned=False, parent=None):
        if isinstance(child, self.tab_page_class):
            page = child
        else:
            page = self.tab_page_class(child)
        page.pinned, page._parent_page = pinned, parent
        self._attach(page, position)
        return page

    def _descends(self, page, parent):
        while page and page.parent_page:
            if page.parent_page == parent: return True
            page = page.parent_page
        return False

    def add_page(self, child, parent=None):
        if not parent: return self.append(child)
        position = self._pinned_count if parent.pinned else self.get_page_position(parent) + 1
        while position < self.n_pages and self._descends(self.get_nth_page(position), parent): position += 1
        return self._insert(child, position, parent=parent)

    def insert(self, child, position): return self._insert(child, max(self._pinned_count, min(position, self.n_pages)))
    def append(self, child): return self._insert(child, self.n_pages)
    def prepend(self, child): return self._insert(child, self._pinned_count)
    def insert_pinned(self, child, position): return self._insert(child, max(0, min(position, self._pinned_count)), True)
    def append_pinned(self, child): return self._insert(child, self._pinned_count, True)
    def prepend_pinned(self, child): return self._insert(child, 0, True)

    def close_page(self, page):
        if page._closing or self.get_page_position(page) < 0: return
        page._closing = True
        self.emit("close-page", page)

    def close_page_finish(self, page, confirm):
        page._closing = False
        if confirm: self._detach(page)

    def close_other_pages(self, page):
        for other in reversed(list(self._store)):
            if other != page and not other.pinned: self.close_page(other)

    def close_pages_before(self, page):
        for other in reversed(list(self._store)[:self.get_page_position(page)]):
            if not other.pinned: self.close_page(other)

    def close_pages_after(self, page):
        for other in reversed(list(self._store)[self.get_page_position(page) + 1:]):
            if not other.pinned: self.close_page(other)

    def _detach(self, page):
        position = self.get_page_position(page)
        if position < 0: return
        if page == self._selected:
            previous, following, parent = self.get_nth_page(position - 1) if position else None, self.get_nth_page(position + 1), page.parent_page
            related = parent and previous and (previous == parent or self._descends(previous, parent))
            self.set_selected_page(previous if related else following or previous)
        self._store.remove(position)
        if page.pinned: self._pinned_count -= 1
        for other in self._store:
            if other.parent_page == page: other._parent_page = page.parent_page
        self._sync_selection()
        self.notify("n-pages")
        if page.pinned: self.notify("n-pinned-pages")
        self.emit("page-detached", page, position)
        if page.get_parent() == self: self.remove(page)

    def transfer_page(self, page, other_view, position):
        view = other_view if isinstance(other_view, TabView) else other_view.get_child()
        if view == self: return
        self._detach(page)
        page._parent_page, page._closing = None, False
        view._attach(page, position)
        view.set_selected_page(page)

    def reorder_page(self, page, position):
        old = self.get_page_position(page)
        low, high = (0, self._pinned_count - 1) if page.pinned else (self._pinned_count, self.n_pages - 1)
        position = max(low, min(position, high))
        if old < 0 or old == position: return False
        self._store.remove(old)
        self._store.insert(position, page)
        self._sync_selection()
        self.emit("page-reordered", page, position)
        return True

    def reorder_backward(self, page): return self.reorder_page(page, self.get_page_position(page) - 1)
    def reorder_forward(self, page): return self.reorder_page(page, self.get_page_position(page) + 1)
    def reorder_first(self, page): return self.reorder_page(page, 0)
    def reorder_last(self, page): return self.reorder_page(page, self.n_pages)

    def _select_offset(self, offset):
        position = self.get_page_position(self._selected) + offset
        if not self._selected or not 0 <= position < self.n_pages: return False
        self.set_selected_page(self.get_nth_page(position))
        return True

    def select_previous_page(self): return self._select_offset(-1)
    def select_next_page(self): return self._select_offset(1)

    def set_page_pinned(self, page, pinned):
        position = self.get_page_position(page)
        if position < 0 or page.pinned == pinned: return
        self._store.remove(position)
        self._pinned_count += 1 if pinned else -1
        self._store.insert(self._pinned_count - 1 if pinned else self._pinned_count, page)
        page.pinned = pinned
        self._sync_selection()
        self.notify("n-pinned-pages")

    def invalidate_thumbnails(self):
        for page in self._store: page.invalidate_thumbnail()

    def do_size_allocate(self, width, height, baseline):
        Gtk.Stack.do_size_allocate(self, width, height, baseline)
        for page in self._store:
            if page == self._selected: continue
            render = bool(self._live and (page.live_thumbnail or not page._image))
            page.set_child_visible(render)
            if render: page.allocate(width, height, baseline, None)

    def do_snapshot(self, snapshot):
        Gtk.Stack.do_snapshot(self, snapshot)
        for page in self._store:
            if self._live and page != self._selected and page.get_child_visible(): self.snapshot_child(page, Gtk.Snapshot())

class TabPicture(Gtk.Widget):
    paintable = _handler = None

    def __init__(self, **kwargs): super().__init__(css_name="picture", css_classes=["card"], overflow=Gtk.Overflow.HIDDEN, hexpand=True, vexpand=True, **kwargs)

    @staticmethod
    def draw(snapshot, paintable, width, height):
        w, h = paintable.get_intrinsic_width(), paintable.get_intrinsic_height()
        if w <= 0 or h <= 0: return
        scale = max(width / w, height / h)
        snapshot.save()
        snapshot.scale(scale, scale)
        paintable.snapshot(snapshot, w, h)
        snapshot.restore()

    def set_paintable(self, paintable):
        if paintable == self.paintable: return
        if self._handler: self.paintable.disconnect(self._handler)
        self.paintable = paintable
        self._handler = paintable.connect("invalidate-contents", queue_draw) if paintable else None
        self.queue_draw()

    def do_snapshot(self, snapshot):
        if self.paintable: self.draw(snapshot, self.paintable, self.get_width(), self.get_height())

class TabThumbnail(Gtk.Box):
    def __init__(self, overview, page, pinned):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_name="tabthumbnail")
        self.overview, self.page, self.pinned = overview, page, pinned
        self.icon = Gtk.Image()
        self.label = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, single_line_mode=True)
        title = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["title"])
        title.append(self.icon)
        title.append(self.label)
        self.picture = None if pinned else TabPicture()
        overlay = Gtk.Overlay(child=Button(callback=self.__class__.activate, child=self.picture or title), vexpand=True)
        overlay.add_overlay(Button(icon_name="view-unpin" if pinned else "window-close", halign=Gtk.Align.END, valign=Gtk.Align.CENTER if pinned else Gtk.Align.START, css_classes=["circular", "flat"], tooltip_text="Unpin Tab" if pinned else "Close Tab", callback=self.__class__.button_clicked))
        self.append(overlay)
        if not pinned: self.append(title)
        self.preview = self.picture or self
        self._handler = page.connect("notify", self.update)
        self.update()

    def update(self, *_):
        page, view = self.page, self.overview.view
        self.label.set_label(page.title or "")
        self.set_tooltip_text(page.tooltip or None)
        icon = page.icon or view and view.default_icon
        if icon and "tab-icon-missing-symbolic" in getattr(icon, "get_names", list)(): icon = None
        TabWidget._toggle(self.icon, "spinner", page.loading)
        if page.loading: self.icon.set_from_icon_name(Spinner.icon)
        elif icon: self.icon.set_from_gicon(icon)
        self.icon.set_visible(bool(page.loading or icon))
        TabWidget._toggle(self, "selected", page.selected)
        if self.picture: self.picture.set_paintable(page._paintable if page.selected or page.live_thumbnail or not page._image else page._image)

    @staticmethod
    def button_clicked(b, *_):
        self = b.get_ancestor(TabThumbnail)
        if not self: return
        view = self.page.get_parent()
        if self.pinned: view.set_page_pinned(self.page, False)
        else: view.close_page(self.page)

    def activate(w):
        self = w.get_ancestor(TabThumbnail)
        if not self: return
        self.overview.activate_page(self.page)

    def release(self):
        self.page.disconnect(self._handler)
        if self.picture: self.picture.set_paintable(None)
        self.unparent()

class TabGrid(Gtk.Widget):
    SPACING = 18
    REORDER_DURATION = 250
    _animation = _drag = _pressed = None
    _factor = 0.0

    def __init__(self, overview, pinned, **kwargs):
        super().__init__(css_name="tabgrid", **kwargs)
        self.overview, self.pinned, self.items, self._shift = overview, pinned, [], {}
        self._start = self._origin = self._position = (0, 0)
        drag = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        for signal, callback in (("drag-begin", self._drag_begin), ("drag-update", self._drag_update), ("drag-end", self._drag_end), ("cancel", self._drag_cancel)): drag.connect(signal, callback)
        self.add_controller(drag)
        click = Gtk.GestureClick(button=0)
        click.connect("released", self._released)
        self.add_controller(click)
        drop = Gtk.DropTarget.new(TabPage, Gdk.DragAction.MOVE)
        drop.connect("drop", self._drop)
        self.add_controller(drop)

    def _shown(self): return [item for item in self.items if item.get_visible()]

    def _geometry(self, width, count):
        spacing, base = self.SPACING, 180 if self.pinned else 260
        columns = max(1 if width < 360 else 2, min(8, (width - spacing) // (base + spacing)))
        card = max(80, min(base + 100, (width - spacing * (columns + 1)) // columns))
        used = max(1, min(columns, count))
        height = 44 if self.pinned else int(card * self.overview._aspect()) + 36
        return columns, card, height, max(0, (width - used * card - (used - 1) * spacing) // 2)

    def _slot(self, index, width, count):
        columns, card, height, left = self._geometry(width, count)
        return left + (index % columns) * (card + self.SPACING), self.SPACING + (index // columns) * (height + self.SPACING)

    def _positions(self):
        items, width = self._shown(), self.get_width()
        positions = {}
        for index, item in enumerate(items):
            x, y = self._slot(index, width, len(items))
            dx, dy = self._shift.get(item, (0, 0))
            positions[item] = (x + dx * self._factor, y + dy * self._factor)
        return positions

    def _nearest(self, x, y, count): return min(((x - self._slot(i, self.get_width(), count)[0]) ** 2 + (y - self._slot(i, self.get_width(), count)[1]) ** 2, i) for i in range(max(1, count)))[1]

    def _set_factor(self, value):
        self._factor = value
        self.queue_allocate()

    def _animate(self):
        TabBox._stop_animation(self._animation)
        self._animation = TimedAnimation(widget=self, value_from=1.0, value_to=0.0, duration=self.REORDER_DURATION, target=self._set_factor)
        self._animation.play()

    def _move(self, items):
        old = self._positions()
        self.items, self._shift = items, {}
        new = self._positions()
        self._shift = {item: (old[item][0] - new[item][0], old[item][1] - new[item][1]) for item in new if item in old}
        if self._shift and self.get_mapped(): self._animate()
        self.queue_resize()

    def set_pages(self, pages):
        current = {item.page: item for item in self.items}
        items = [current.pop(page, None) or TabThumbnail(self.overview, page, self.pinned) for page in pages]
        for item in current.values():
            if item == self._drag: self._drag = self._pressed = None
            item.release()
        for item in items:
            if not item.get_parent(): item.set_parent(self)
            item.update()
        if items != self.items: self._move(items)

    def do_get_request_mode(self): return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL: return 116, 300, -1, -1
        count = len(self._shown())
        if not count: return 0, 0, -1, -1
        columns, card, height, left = self._geometry(for_size if for_size > 0 else 600, count)
        total = (count + columns - 1) // columns * (height + self.SPACING) + self.SPACING
        return total, total, -1, -1

    def do_size_allocate(self, width, height, baseline):
        positions = self._positions()
        card, card_height = self._geometry(width, len(positions))[1:3]
        for item, position in positions.items():
            x, y = self._position if item == self._drag else position
            item.measure(Gtk.Orientation.HORIZONTAL, -1)
            item.allocate(card, card_height, -1, Gsk.Transform.new().translate(Graphene.Point().init(x, y)))

    def _item_at(self, x, y):
        widget = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if widget and not isinstance(widget, TabThumbnail):
            widget = widget.get_ancestor(TabThumbnail)
        return widget

    def _released(self, gesture, n_press, x, y):
        item, view, button = self._item_at(x, y), self.overview.view, gesture.get_current_button()
        if not item or self._drag: return
        if button == Gdk.BUTTON_MIDDLE and not self.pinned: view.close_page(item.page)
        elif button == Gdk.BUTTON_SECONDARY: self.overview._popup_menu(item.page, *TabBox._point(self, self.overview._overview, x, y))

    def _drag_begin(self, gesture, x, y): self._pressed, self._start = self._item_at(x, y), (x, y)

    def _drag_update(self, gesture, dx, dy):
        if not self._pressed or self.overview._entry.get_text(): return
        if not self._drag:
            if not self.drag_check_threshold(0, 0, int(dx), int(dy)): return
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._origin = self._positions()[self._pressed]
            self._drag = self._pressed
            self._drag.add_css_class("dragging")
            self._drag.insert_before(self, None)
        self._position = (self._origin[0] + dx, self._origin[1] + dy)
        x, y = TabBox._point(self, self.overview, self._start[0] + dx, self._start[1] + dy)
        if not (0 <= x <= self.overview.get_width() and 0 <= y <= self.overview.get_height()): return self._begin_external(gesture)
        index = self._nearest(*self._position, len(self.items))
        if index != self.items.index(self._drag):
            items = [item for item in self.items if item != self._drag]
            items.insert(index, self._drag)
            self._move(items)
        self.queue_allocate()

    def _reset_drag(self):
        item = self._drag
        self._drag = self._pressed = None
        if not item: return
        item.remove_css_class("dragging")
        x, y = self._slot(self.items.index(item), self.get_width(), len(self.items))
        self._shift = {item: (self._position[0] - x, self._position[1] - y)}
        self._animate()

    def _drag_end(self, gesture, dx, dy):
        item = self._drag
        if not item:
            self._pressed = None
            return
        position = self.items.index(item) + (0 if self.pinned else self.overview.view.n_pinned_pages)
        self._reset_drag()
        self.overview.view.reorder_page(item.page, position)

    def _drag_cancel(self, gesture, sequence):
        self._reset_drag()
        self.overview._sync()

    def _begin_external(self, gesture):
        item, native, device, overview = self._drag, self.get_native(), gesture.get_current_event_device(), self.overview
        if not device or not native or not native.get_surface(): return
        page = item.page
        hot_x, hot_y = self._start[0] - self._origin[0], self._start[1] - self._origin[1]
        success, point = self.compute_point(native, Graphene.Point().init(self._position[0], self._position[1]))
        content = Gdk.ContentProvider.new_for_value(GObject.Value(TabPage, page))
        drag = Gdk.Drag.begin(native.get_surface(), device, content, Gdk.DragAction.MOVE, round(point.x), round(point.y))
        if not drag: return
        paintable = Gtk.WidgetPaintable.new(item).get_current_image()
        picture = Gtk.Picture(paintable=paintable, can_shrink=False, css_classes=["tab-drag-icon"])
        Gtk.DragIcon.get_for_drag(drag).set_child(picture)
        drag.set_hotspot(int(hot_x), int(hot_y))
        self._drag = self._pressed = None
        overview._external = (drag, page)
        gesture.set_state(Gtk.EventSequenceState.DENIED)
        drag.connect("dnd-finished", overview._external_finished)
        drag.connect("cancel", overview._external_cancelled)
        TabView.set_transferring(True)
        overview._sync()

    def _drop(self, target, page, x, y):
        view, source = self.overview.view, TabBox._dragging
        if not view: return False
        if source: page = source._external_page
        card, height = self._geometry(self.get_width(), len(self.items))[1:3]
        index = self._nearest(x - card / 2, y - height / 2, len([item for item in self.items if item.page != page]) + 1)
        TabView.move_page(page, view, index, self.pinned)
        if source:
            source._external_result = True
            Task.invoke(source._finish_committed_drag, source._external_drag)
        return True

class TabOverview(Object, Gtk.Widget):
    DURATION = 400
    RADIUS = 12
    _view = _animation = _external = _focus = _origin_page = None
    _is_open = _grab_pending = False
    _progress = 0.0
    _tick = 0
    enable_search = GObject.Property(type=bool, default=True)
    enable_new_tab = GObject.Property(type=bool, default=False)
    secondary_menu = GObject.Property(type=Gio.MenuModel)

    @GObject.Property(type=TabView)
    def view(self): return self._view

    @view.setter
    def view(self, value):
        if value == self._view: return
        if self._view:
            for handler in self._handlers:
                if hasattr(handler, "unbind"): handler.unbind()
                else: self._view.disconnect(handler)
            self._view._live = False
        self._view = value
        self._handlers = ([value.connect(signal, self._sync) for signal in ("page-attached", "page-detached", "page-reordered", "notify::selected-page", "notify::n-pinned-pages")] + [value.bind_property("n-pages", self.title, "label", DEFAULT_BIND, self.__class__.title_bind)]) if value else []
        if value: value._live = self._is_open
        self._sync()

    @staticmethod
    def title_bind(b, v): return f"{v} Tab" + ("" if v == 1 else "s")

    @GObject.Property(type=Gtk.Widget)
    def child(self): return self._bin.child

    @child.setter
    def child(self, value): self._bin.set_child(value)

    @GObject.Property(type=bool, default=False)
    def open(self): return self._is_open

    @open.setter
    def open(self, value):
        if value == self._is_open or value and not self.view: return
        self._is_open = value
        root = self.get_root()
        if value:
            self._focus = root.get_focus() if root else None
            self._origin_page = self.view.selected_page
            self._overview.set_child_visible(True)
            self.view._live = self._grab_pending = True
            self._sync()
        else: self.search.set_search_mode(False)
        self._bin.set_can_target(not value)
        self._bin.set_can_focus(not value)
        self._overview.set_can_target(value)
        if not value:
            page = self.view.selected_page if self.view else None
            if page and page != self._origin_page: page.child_focus(Gtk.DirectionType.TAB_FORWARD)
            elif self._focus: self._focus.grab_focus()
            self._focus = self._origin_page = None
        TabBox._stop_animation(self._animation)
        if not self.get_settings().get_property("gtk-enable-animations") or not self.get_mapped():
            self._set_progress(float(value))
            self._animation_done()
            return
        self._animation = TimedAnimation(widget=self, value_from=self._progress, value_to=float(value), duration=self.DURATION, target=self._set_progress, easing=self._ease)
        self._animation.connect("done", self._animation_done)
        self._animation.play()

    @GObject.Signal(flags=GObject.SignalFlags.RUN_LAST, return_type=GObject.Object, accumulator=GObject.signal_accumulator_first_wins)
    def create_tab(self): return None

    def __init__(self, view=None, child=None, **kwargs):
        kwargs.setdefault("css_name", "taboverview")
        kwargs.setdefault("overflow", Gtk.Overflow.HIDDEN)
        self._bin = Bin(css_classes=["child"])
        self._overview = ToolbarView(css_classes=["overview"])
        self._handlers = []
        super().__init__(**kwargs)
        self.title = Title()
        header = HeaderBar(title_widget=self.title)
        header.pack_end(Button(t=Gtk.MenuButton, icon_name="view-more", bindings=[(self, "secondary-menu", None, "menu-model", DEFAULT_BIND), (None, "menu-model", None, "visible", DEFAULT_BIND, bool_bind)]))
        self._entry = Gtk.SearchEntry(placeholder_text="Search tabs", hexpand=True)
        self._entry.connect("search-changed", self._filter)
        self._pinned_grid = TabGrid(self, True)
        self._grid = TabGrid(self, False, vexpand=True)
        grids = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        grids.append(self._pinned_grid)
        grids.append(self._grid)
        overlay = Gtk.Overlay(child=ScrolledWindow(child=Gtk.Viewport(child=grids, scroll_to_focus=True), hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True), vexpand=True)
        self._status = StatusPage(can_target=False, visible=False)
        box = Gtk.Box()
        for i in (Gtk.Image(icon_name="tab-new-symbolic"), Gtk.Label(label="New Tab")): box.append(i)
        overlay.add_overlay(self._status)
        overlay.add_overlay(Button(child=box, halign=Gtk.Align.CENTER, valign=Gtk.Align.END, css_classes=["new-tab-button", "pill", "suggested-action"], callback=self.request_tab, bindings=[(self, "enable-new-tab", None, "visible", DEFAULT_BIND)]))
        self._overview.add_top_bar(header)
        self._overview.set_content(overlay)
        self._menu = Gtk.PopoverMenu(has_arrow=False, halign=Gtk.Align.START)
        self._menu.set_parent(self._overview)
        self._bin.set_parent(self)
        self._overview.set_parent(self)
        self._overview.set_child_visible(False)
        actions = Gio.SimpleActionGroup()
        for name in ("open", "close"):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", self.__class__._action, self)
            actions.add_action(action)
        self.insert_action_group("overview", actions)
        self.search = search = Gtk.SearchBar(child=Clamp(child=self._entry, maximum_size=400, hexpand=True))
        search.connect_entry(self._entry)
        search.set_key_capture_widget(self._overview)
        header.pack_start(Button(bindings=[(None, "active", search, "search-mode-enabled", SYNC_BIND), (self, "enable-search", None, "visible", DEFAULT_BIND)], t=Gtk.ToggleButton, icon_name="system-search", tooltip_text="Search Tabs"))
        self._overview.add_top_bar(search)
        key = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        key.connect("key-pressed", self.__class__._key_pressed)
        self.add_controller(key)
        if child: self.child = child
        if view: self.view = view
        if App.default: App.default.set_accels_for_action("overview.search", ["<primary>f"])

    @staticmethod
    def _ease(t): return 1.0 if t >= 1 else 1 - 2 ** (-10 * t)

    @staticmethod
    def _lerp(a, b, t): return a + (b - a) * t

    def set_open(self, value):
        if value != self.open: self.open = value

    def request_tab(self, *_):
        page = self.emit("create-tab")
        if page: self.activate_page(page)

    def activate_page(self, page):
        page.get_parent().set_selected_page(page)
        self.set_open(False)

    def _action(action, parameter, self): self.set_open(action.get_name() == "open")

    def _key_pressed(e, v, c, s):
        self = e.get_widget()
        if not self.open: return False
        if v == Gdk.KEY_Escape:
            if self.search.get_search_mode(): self.search.set_search_mode(False)
            else: self.set_open(False)
            return True
        if v in (Gdk.KEY_f, Gdk.KEY_F):
            self.search.set_search_mode(not self.search.get_search_mode())
            return True

    def _popup_menu(self, page, x, y):
        if not self.view.menu_model: return
        self.view.emit("setup-menu", page)
        area = Gdk.Rectangle()
        area.x, area.y, area.width, area.height = round(x), round(y), 1, 1
        self._menu.set_menu_model(self.view.menu_model)
        self._menu.set_pointing_to(area)
        self._menu.popup()

    def _sync(self, *_):
        if not self._is_open and not self._overview.get_child_visible(): return
        dragged = self._external[1] if self._external else None
        pages = [page for page in self.view._store if page != dragged] if self.view else []
        self._pinned_grid.set_pages([page for page in pages if page.pinned])
        self._grid.set_pages([page for page in pages if not page.pinned])
        self._filter()
        if self.view: self.view.queue_allocate()
        if not self._tick: self._tick = self.add_tick_callback(self._capture)

    def _filter(self, *_):
        query, shown = self._entry.get_text().casefold(), 0
        for grid in (self._pinned_grid, self._grid):
            for item in grid.items:
                item.set_visible(query in f"{item.page.title}\n{item.page.tooltip}\n{item.page.keyword}".casefold())
                shown += item.get_visible()
            grid.queue_resize()
        self._status.set_properties(visible=not shown, icon_name="edit-find-symbolic" if query else "view-grid-symbolic", title="No Results" if query else "No Open Tabs")

    def _selected_item(self):
        page = self.view.selected_page if self.view else None
        return next((item for grid in (self._grid, self._pinned_grid) for item in grid.items if item.page == page), None)

    def _capture(self, widget, clock):
        if not self._is_open:
            self._tick = 0
            return False
        pending = False
        for page in self.view._store if self.view else []:
            if page.selected or page.live_thumbnail or page._image: continue
            image = page._paintable.get_current_image()
            if page.get_mapped() and image.get_intrinsic_width() > 0:
                page._image = image
                page.notify("live-thumbnail")
                self.view.queue_allocate()
            else: pending = True
        item = self._selected_item()
        if self._grab_pending and item and item.get_width() > 0:
            item.grab_focus()
            self._grab_pending = False
        if pending: self.view.queue_draw()
        if not pending and not self._grab_pending: self._tick = 0
        return bool(self._tick)

    def _aspect(self):
        width, height = (self.view.get_width(), self.view.get_height()) if self.view else (0, 0)
        return max(.4, min(1.8, height / width)) if width and height else .75

    def _set_progress(self, value):
        self._progress = value
        selected = self._selected_item()
        for grid in (self._pinned_grid, self._grid):
            for item in grid.items: item.preview.set_opacity(0.0 if item == selected and 0 < value < 1 else 1.0)
        self.queue_draw()

    def _animation_done(self, *_):
        if self._is_open: return
        self._overview.set_child_visible(False)
        for grid in (self._pinned_grid, self._grid): grid.set_pages([])
        if self.view:
            self.view._live = False
            self.view.queue_allocate()
        self.queue_draw()

    def _external_finished(self, drag):
        if not self._external or self._external[0] != drag: return
        self._external = None
        TabView.set_transferring(False)
        self._sync()

    def _external_cancelled(self, drag, reason):
        if not self._external or self._external[0] != drag: return True
        page = self._external[1]
        if reason == Gdk.DragCancelReason.NO_TARGET:
            view = self.view.emit("create-window")
            if view: TabView.move_page(page, view if isinstance(view, TabView) else view.get_child(), 0, page.pinned)
        self._external_finished(drag)
        drag.drop_done(True)
        return True

    def do_measure(self, orientation, for_size):
        sizes = [widget.measure(orientation, for_size)[:2] for widget in (self._bin, self._overview)]
        return max(size[0] for size in sizes), max(size[1] for size in sizes), -1, -1

    def do_size_allocate(self, width, height, baseline):
        for widget in (self._bin, self._overview):
            if widget.get_child_visible(): widget.allocate(width, height, baseline, None)
        self._menu.present()

    def do_snapshot(self, snapshot):
        if not self._overview.get_child_visible(): return self.snapshot_child(self._bin, snapshot)
        progress, item = self._progress, self._selected_item()
        self.snapshot_child(self._overview, snapshot)
        if progress >= 1: return self.snapshot_child(self._bin, Gtk.Snapshot())
        found, thumb = item.preview.compute_bounds(self) if item else (False, None)
        if not found:
            snapshot.push_opacity(1 - progress)
            self.snapshot_child(self._bin, snapshot)
            snapshot.pop()
            return
        width, height = self.get_width(), self.get_height()
        found, area = self.view.compute_bounds(self._bin)
        start = (area.get_x(), area.get_y(), area.get_width(), area.get_height()) if found else (0, 0, width, height)
        end = (thumb.get_x(), thumb.get_y(), thumb.get_width(), thumb.get_height())
        x, y, w, h = (self._lerp(a, b, progress) for a, b in zip((0, 0, width, height), end))
        cx, cy, cw, ch = (self._lerp(a, b, progress) for a, b in zip(start, end))
        root = self.get_root()
        square = isinstance(root, Gtk.Window) and (root.is_maximized() or root.is_fullscreen())
        card = Gsk.RoundedRect()
        card.init_from_rect(Graphene.Rect().init(x, y, w, h), self._lerp(0 if square else self.RADIUS, self.RADIUS, progress))
        shadow = Gdk.RGBA()
        shadow.parse(f"rgba(0, 0, 0, {.3 * min(1.0, progress * 4)})")
        snapshot.append_outset_shadow(card, shadow, 0, 4, 0, 16)
        snapshot.push_rounded_clip(card)
        snapshot.push_opacity(1 - progress)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x, y))
        snapshot.scale(w / width, w / width)
        self.snapshot_child(self._bin, snapshot)
        snapshot.restore()
        snapshot.pop()
        snapshot.save()
        snapshot.translate(Graphene.Point().init(cx, cy))
        snapshot.push_clip(Graphene.Rect().init(0, 0, cw, ch))
        TabPicture.draw(snapshot, item.page._paintable, cw, ch)
        snapshot.pop()
        snapshot.restore()
        snapshot.pop()

    def do_dispose(self):
        self.view = None
        while self.get_first_child(): self.get_first_child().unparent()

class TabWidget(Object, Gtk.Overlay):
    @staticmethod
    def _toggle(widget, name, enabled):
        if enabled: widget.add_css_class(name)
        else: widget.remove_css_class(name)

    @staticmethod
    def close_clicked(b):
        self = b.get_ancestor(TabWidget)
        if self and self.page and self.bar.view: Task.invoke(self.bar.view.close_page, self.page)

    def _set_tab_offset(self, value):
        self._reorder_offset = value
        if self.get_parent(): self.get_parent().queue_allocate()

    @staticmethod
    def _set_appearance_progress(self, progress):
        self._appearance_progress = max(0.0, min(1.0, float(progress)))
        self.set_opacity(self._appearance_progress)
        if self.get_parent(): self.get_parent().queue_resize()

    def __init__(self, bar, page, **kwargs):
        kwargs.setdefault("css_name", "tab")
        kwargs.setdefault("valign", Gtk.Align.START)
        kwargs.setdefault("focusable", True)
        kwargs.setdefault("child", Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, hexpand=True))
        super().__init__(**kwargs)
        self.bar, self.page = bar, page
        self._reorder_offset = 0.0
        self._appearance_progress = 1.0
        self._animate_on_insert = False
        self.icon = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["tab-icon"])
        self.label = Gtk.Label(single_line_mode=True, ellipsize=Pango.EllipsizeMode.END, xalign=.5, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, hexpand=True, css_classes=["tab-title"])
        self.get_child().append(self.icon)
        self.get_child().append(self.label)
        self.add_overlay(Button(icon_name="window-close", halign=Gtk.Align.END, valign=Gtk.Align.CENTER, css_classes=["flat", "round", "tab-close-button"], callback=TabWidget.close_clicked))
        self.set_measure_overlay(self.get_last_child(), False)
        self.binds = [page.bind_property("title", self.label, "label", DEFAULT_BIND), page.bind_property("tooltip", self, "tooltip-text", DEFAULT_BIND)]
        self._page_handlers = [page.connect(f"notify::{name}", self._page_changed) for name in ("icon", "loading", "pinned") if page.find_property(name)]
        self._update()

    def _page_changed(self, page, pspec):
        self._update()
        if pspec.name == "pinned" and self.bar.view and not self.bar._sync_frozen: self.bar._sync_order()

    def _update(self):
        self._update_icon()
        self.label.set_visible(not self.page.get_pinned())
        self._toggle(self, "loading", self.page.get_loading())
        self._toggle(self, "pinned", self.page.get_pinned())

    def _update_icon(self):
        if not self.page: return
        loading = self.page.get_loading()
        self._toggle(self.icon, "spinner", loading)
        if loading:
            self.icon.set_from_icon_name(Spinner.icon)
        else:
            icon = self.page.get_icon() or self.bar.view and self.bar.view.get_default_icon()
            if icon and "tab-icon-missing-symbolic" in getattr(icon, "get_names", list)(): icon = None
            if icon: self.icon.set_from_gicon(icon)
            else: self.icon.clear()
        self.icon.set_visible(bool(loading or icon))

    def set_selected(self, selected):
        self.unset_state_flags(Gtk.StateFlags.ACTIVE | Gtk.StateFlags.SELECTED)
        if selected: self.set_state_flags(Gtk.StateFlags.SELECTED, False)

    def unbind(self):
        for binding in self.binds: binding.unbind()
        for handler in self._page_handlers: self.page.disconnect(handler)
        self.binds, self._page_handlers = [], []

    def do_dispose(self):
        self.unbind()
        self.page = None
        while self.get_first_child(): self.get_first_child().unparent()

class TabBox(Object, Gtk.Widget, Gtk.Scrollable, Gtk.Orientable):
    _dragging = None
    view = GObject.Property(type=GObject.Object)
    pinned = GObject.Property(type=bool, default=False)
    expand_tabs = GObject.Property(type=bool, default=True)
    orientation = GObject.Property(type=Gtk.Orientation, default=Gtk.Orientation.HORIZONTAL)
    hadjustment = GObject.Property(type=Gtk.Adjustment)
    vadjustment = GObject.Property(type=Gtk.Adjustment)
    hscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    MIN_TAB_WIDTH = 150
    MAX_TAB_WIDTH = 220
    PINNED_TAB_WIDTH = 44
    PREFERRED_TAB_WIDTH = 140
    TAB_SPACING = 5
    REORDER_ANIMATION_DURATION = 250
    SCROLL_ANIMATION_DURATION = 200
    VISIBILITY_ANIMATION_DURATION = 200
    DND_THRESHOLD = 28
    AUTOSCROLL_SPEED = 1.1

    @staticmethod
    def _page_position(view, page):
        if view == None or page == None: return -1
        return next((index for index in range(view.get_n_pages()) if view.get_nth_page(index) == page), -1)

    @staticmethod
    def _bezier(t, a, b): return 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t * t * b + t ** 3

    @staticmethod
    def _ease(value):
        value = max(0.0, min(1.0, value))
        low, high = 0.0, 1.0
        for _ in range(22):
            middle = (low + high) / 2
            if TabBox._bezier(middle, .25, .25) < value: low = middle
            else: high = middle
        return TabBox._bezier((low + high) / 2, .1, 1.0)

    @staticmethod
    def _animation_easing(value): return TabBox._ease(1 - (1 - value) ** 3)

    def _animate(self, start, end, duration, target, done=None, *args):
        animation = TimedAnimation(widget=self, value_from=start, value_to=end, duration=duration, target=target, easing=TabBox._animation_easing)
        if done: animation.connect("done", done, *args)
        animation.play()
        return animation

    @staticmethod
    def _stop_animation(animation):
        if animation and animation._tick_id:
            animation.widget.remove_tick_callback(animation._tick_id)
            animation._tick_id = 0

    @staticmethod
    def _point(source, target, x, y):
        success, point = source.compute_point(target, Graphene.Point().init(float(x), float(y)))
        return (point.x, point.y) if success else (x, y)

    @staticmethod
    def _reparent(widget, parent):
        if widget.get_parent() == parent: return
        if widget.get_parent(): widget.unparent()
        widget.set_parent(parent)

    @staticmethod
    def _snapshot_picture(tab, css_classes):
        paintable = getattr(tab, "_drag_snapshot", None) or Gtk.WidgetPaintable.new(tab).get_current_image()
        return Gtk.Picture(paintable=paintable, can_shrink=True, content_fit=Gtk.ContentFit.FILL, can_target=False, css_classes=css_classes)

    def _clear_scroll_animation(self, *args):
        self._scroll_animation = None

    def __init__(self, bar=None, view=None, pinned=False, orientation=Gtk.Orientation.HORIZONTAL, expand_tabs=True, **kwargs):
        kwargs.setdefault("css_name", "tabbox")
        kwargs.setdefault("overflow", Gtk.Overflow.HIDDEN)
        kwargs.setdefault("hexpand", True)
        kwargs.setdefault("vexpand", True)
        super().__init__(**kwargs)
        self.bar, self.view, self.pinned, self.orientation, self.expand_tabs = bar, view, pinned, orientation, expand_tabs
        self._tabs = []
        self._positions, self._widths, self._animations, self._appearance_animations, self._closing, self._adjustment_handlers = {}, {}, {}, {}, {}, {}
        self._slot_size = self.PREFERRED_TAB_WIDTH
        self._content_size = self._autoscroll_tick_id = self._scroll_target = 0
        self._configuring = self._autoscrolling = self._external_result = False
        self._pressed_tab = self._drag_tab = self._reorder_placeholder = self._target_box = None
        self._external_widget = self._external_drag = self._icon = self._picture = self._scroll_animation = self._pending_positions = None
        self._preview = self._drop_placeholder = self._drop_source = self._drop_source_widget = None
        self._drag_index = self._drop_index = -1
        self._drag_pointer = self._drop_pointer = 0.0
        gesture = Gtk.GestureDrag(button=Gdk.BUTTON_PRIMARY)
        for signal, callback in (("drag-begin", self._gesture_drag_begin), ("drag-update", self._gesture_drag_update), ("drag-end", self._gesture_drag_end), ("cancel", self._gesture_drag_cancelled)):
            gesture.connect(signal, callback)
        self.add_controller(gesture)
        self._drop_target = Gtk.DropTarget.new(GObject.TYPE_OBJECT, Gdk.DragAction.MOVE)
        self._set_drop_page_type()
        self._drop_target.set_preload(True)
        for signal, callback in (("enter", self._drop_motion), ("motion", self._drop_motion), ("leave", self._drop_leave), ("drop", self._drop)):
            self._drop_target.connect(signal, callback)
        self.add_controller(self._drop_target)
        self.connect("notify::hadjustment", self._adjustment_changed)
        self.connect("notify::vadjustment", self._adjustment_changed)
        self.connect("notify::orientation", queue_resize)
        self.connect("map", self._animate_pending_insertions)
        self._adjustment_changed()

    @property
    def _horizontal(self): return self.orientation == Gtk.Orientation.HORIZONTAL

    def _axis(self, x, y): return x if self._horizontal else y

    def _set_drop_page_type(self, page=None):
        if not page and self.view and self.view.get_n_pages(): page = self.view.get_nth_page(0)
        self._drop_target.set_gtypes([page.__gtype__ if page else GObject.TYPE_OBJECT])

    def do_measure(self, orientation, for_size):
        items = self._layout_items()
        if orientation == self.orientation:
            if not items: return 0, 0, -1, -1
            spacing = self.TAB_SPACING * (len(items) + 1)
            minimum = self._minimum_slot_size(items)
            natural = minimum if self.pinned else max(minimum, self.PREFERRED_TAB_WIDTH)
            return len(items) * minimum + spacing, len(items) * natural + spacing, -1, -1
        sizes = [item.measure(orientation, for_size if for_size and for_size > 0 else -1)[:2] for item in items]
        return max((size[0] for size in sizes), default=0), max((size[1] for size in sizes), default=0), -1, -1

    def _layout_items(self):
        items = list(self._tabs)
        for item, index in sorted(self._closing.items(), key=return_ind_1):
            if item.get_parent() == self and item not in items: items.insert(min(len(items), index), item)
        if self._drag_tab in items and self._reorder_placeholder:
            items.remove(self._drag_tab)
            items.insert(max(0, min(len(items), self._drag_index)), self._reorder_placeholder)
        if self._drop_placeholder:
            if self._drop_source_widget in items: items.remove(self._drop_source_widget)
            if self._drop_placeholder not in items: items.insert(max(0, min(len(items), self._drop_index)), self._drop_placeholder)
        return items

    def _axis_adjustment(self):
        name = "hadjustment" if self._horizontal else "vadjustment"
        if not getattr(self, name): setattr(self, name, Gtk.Adjustment())
        return getattr(self, name)

    def _tab_main_size(self, tab):
        size = self._axis(tab.get_width(), tab.get_height()) or tab.measure(self.orientation, -1)[1]
        return max(1, size or self._widths.get(tab, self._slot_size))

    def _adjustment_changed(self, *_):
        for name in ("hadjustment", "vadjustment"):
            adjustment = getattr(self, name)
            previous, handlers = self._adjustment_handlers.get(name, (None, []))
            if previous == adjustment: continue
            for handler in handlers: previous.disconnect(handler)
            self._adjustment_handlers.pop(name, None)
            if adjustment: self._adjustment_handlers[name] = (adjustment, [adjustment.connect(signal, self._adjustment_value_changed) for signal in ("value-changed", "changed")])
        self.queue_allocate()

    def _adjustment_value_changed(self, adjustment):
        if self._configuring: return
        if adjustment == self._axis_adjustment():
            if self._drag_tab:
                self._drag_pointer = self._drag_local_main + adjustment.get_value()
                self._update_reorder_index(self._autoscrolling)
            if self._preview:
                self._drop_pointer = self._drop_local_main + adjustment.get_value()
                self._update_drop_index(self._autoscrolling)
        self.queue_allocate()

    def _minimum_slot_size(self, items):
        if self._drag_tab: items = [*items, self._drag_tab]
        child = max((item.measure(self.orientation, -1)[0] for item in items if isinstance(item, TabWidget)), default=0)
        return max(self.PINNED_TAB_WIDTH if self.pinned else self.MIN_TAB_WIDTH, child)

    def _size_plan(self, items, main_size):
        spacing = self.TAB_SPACING
        progresses = [max(0.0, min(1.0, getattr(item, "_appearance_progress", 1.0))) for item in items]
        total = sum(progresses)
        if not items: return [], 0
        if total <= .000001: return [-spacing] * len(items), spacing
        minimum = self._minimum_slot_size(items)
        if self.pinned: base = max(self.PINNED_TAB_WIDTH - spacing, minimum)
        elif self.expand_tabs: base = max(minimum, int(max(0.0, main_size - (total + 1) * spacing) * max(progresses) / total + .999999))
        else: base = max(minimum, min(self.MAX_TAB_WIDTH - spacing, max(minimum, self.PREFERRED_TAB_WIDTH)))
        widths = [int((base + spacing) * progress) - spacing for progress in progresses]
        return widths, sum(max(0, width + spacing) for width in widths) + spacing

    def _planned_widths(self, items): return self._size_plan(items, self._axis(self.get_width(), self.get_height()))[0]

    def _allocate_item(self, item, position, size, width, height, baseline):
        width, height = (size, height) if self._horizontal else (width, size)
        if isinstance(item, TabWidget):
            width = max(width, item.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
            height = max(height, item.measure(Gtk.Orientation.VERTICAL, width)[0])
            if item._appearance_progress < 1.0: item.set_opacity(item._appearance_progress)
        point = Graphene.Point().init(float(self._axis(position, 0)), float(self._axis(0, position)))
        item.allocate(width, height, baseline, Gsk.Transform.new().translate(point))

    def do_size_allocate(self, width, height, baseline):
        items = self._layout_items()
        main_size, cross_size = (width, height) if self._horizontal else (height, width)
        widths, self._content_size = self._size_plan(items, main_size)
        self._slot_size = max(1, max((max(0, size) for size in widths), default=self.PREFERRED_TAB_WIDTH))
        adjustment = self._axis_adjustment()
        other = self.vadjustment if self._horizontal else self.hadjustment
        self._configuring = True
        adjustment.configure(adjustment.get_value(), 0, max(self._content_size, main_size), max(1, self._slot_size * .1), max(1, main_size * .9), main_size)
        if other: other.configure(other.get_value(), 0, cross_size, 1, max(1, cross_size), cross_size)
        self._configuring = False
        value = adjustment.get_value()
        self._positions, self._widths = {}, {}
        start = self.TAB_SPACING
        for item, size in zip(items, widths):
            self._positions[item], self._widths[item] = start, max(0, size)
            if item.get_parent() == self: self._allocate_item(item, start + getattr(item, "_reorder_offset", 0.0) - value, max(0, size), width, height, baseline)
            start += max(0, size + self.TAB_SPACING)
        if self._drag_tab and self._drag_tab.get_parent() == self:
            self._allocate_item(self._drag_tab, self._drag_pointer - self._drag_offset - value, self._drag_width, width, height, baseline)
        elif self._preview:
            size = self._widths.get(self._drop_placeholder, self._slot_size)
            self._allocate_item(self._preview, self._drop_pointer - self._drop_hotspot(self._preview) - value, size, width, height, baseline)
        if self._preview: self._allocate_preview_source(width, height, baseline)

    def _allocate_preview_source(self, width, height, baseline):
        preview = self._preview
        source = preview._source_tab
        slot = int(self._slot_size)
        target_width = max(1, self._axis(slot, width), source.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
        target_height = max(1, self._axis(height, slot), source.measure(Gtk.Orientation.VERTICAL, target_width)[0])
        source.allocate(target_width, target_height, baseline, Gsk.Transform.new().translate(Graphene.Point().init(float(-target_width - 10000), 0.0)))
        clock = self.get_frame_clock()
        if (target_width, target_height) == preview._size or not clock: return
        preview._size = (target_width, target_height)
        if not preview._capture_id: preview._capture_id = clock.connect("after-paint", self._capture_preview, preview)

    def _capture_preview(self, clock, preview):
        clock.disconnect(preview._capture_id)
        preview._capture_id = 0
        if preview == self._preview: preview.set_paintable(Gtk.WidgetPaintable.new(preview._source_tab).get_current_image())

    def _position_of(self, tab, index=0): return self._positions.get(tab, self.TAB_SPACING + index * (self._slot_size + self.TAB_SPACING)) + getattr(tab, "_reorder_offset", 0.0)

    def _visual_positions(self):
        positions = {tab: self._position_of(tab, index) for index, tab in enumerate(self._tabs)}
        if self._drag_tab in positions: positions[self._drag_tab] = self._drag_pointer - self._drag_offset
        return positions

    def _sync_child_order(self):
        children = [i for i in self]
        items = [item for item in self._layout_items() if item.get_parent() == self]
        top = self._drag_tab or self._preview
        ordered = items + [item for item in children if item not in items and item != top]
        if top in children: ordered.append(top)
        previous = None
        for child in ordered:
            if child.get_prev_sibling() != previous: child.insert_after(self, previous)
            previous = child

    def set_tabs(self, tabs):
        if tabs and tabs[0].page: self._set_drop_page_type(tabs[0].page)
        pending, self._pending_positions = self._pending_positions, None
        old_positions = self._visual_positions() if pending == None else pending
        tabs = list(tabs)
        unchanged = self._tabs == tabs
        for tab in tabs:
            if tab == self._external_widget and not tab.get_parent(): continue
            self._reparent(tab, self)
        for tab in self._tabs:
            if tab not in tabs and tab != self._external_widget and tab.get_parent() == self: tab.unparent()
        self._tabs = tabs
        self._sync_child_order()
        if not unchanged or pending != None: self._animate_reflow(old_positions)
        if unchanged: self.queue_allocate()
        else:
            for tab in tabs: tab.__dict__.pop("_drop_start_position", None)
            self.queue_resize()

    def detach_page(self, page, tab=None, animate=False):
        if tab == None: tab = next((item for item in self._tabs if item.page == page), None)
        if not tab or tab not in self._tabs and tab.get_parent() != self: return False
        old_positions = self._visual_positions()
        index = self._tabs.index(tab) if tab in self._tabs else self._closing.get(tab, len(self._tabs))
        if tab in self._tabs: self._tabs.remove(tab)
        closing = bool(animate and self.get_mapped() and tab.get_parent() == self and tab != self._external_widget)
        if closing:
            tab.set_properties(can_target=False, opacity=1)
            self._close_item(tab, index)
        elif tab != self._external_widget and tab.get_parent() == self:
            tab.unparent()
        self._animate_reflow(old_positions)
        self._sync_child_order()
        self.queue_resize()
        return closing

    def _close_item(self, item, index):
        self._finish_appearance(item)
        self._closing[item] = index
        def f(v, i=item): TabWidget._set_appearance_progress(i, v)
        self._appearance_animations[item] = self._animate(item._appearance_progress, 0.0, self.VISIBILITY_ANIMATION_DURATION, f, self._closing_animation_done, item)

    def _finish_appearance(self, item):
        self._stop_animation(self._appearance_animations.pop(item, None))
        self._closing.pop(item, None)

    def _closing_animation_done(self, animation, item):
        self._appearance_animations.pop(item, None)
        self._closing.pop(item, None)
        if item.get_parent() == self: item.unparent()
        item.set_opacity(1.0)
        item._appearance_progress = 1.0
        if isinstance(item, TabWidget): item.unbind()
        self.queue_resize()

    def _animate_insertion(self, item):
        if not self.get_mapped():
            item._animate_on_insert, item._appearance_progress = True, 0.0
            item.set_opacity(1.0)
            return
        item._animate_on_insert = False
        self._stop_animation(self._appearance_animations.pop(item, None))
        progress = item._appearance_progress
        def f(v, i=item): TabWidget._set_appearance_progress(i, v)
        if progress >= .999 or not self._animations_enabled():
            f(1.0)
            return
        item.set_opacity(progress)
        self._appearance_animations[item] = self._animate(progress, 1.0, max(1, round(self.VISIBILITY_ANIMATION_DURATION * (1.0 - progress))), f)

    def _animate_pending_insertions(self, *_):
        for tab in list(self._tabs):
            if tab._animate_on_insert: self._animate_insertion(tab)

    def _animations_enabled(self): return self.get_settings().get_property("gtk-enable-animations")

    def select_page(self, page):
        for tab in self._tabs:
            tab.set_selected(tab.page == page)
            if tab.page == page: self._scroll_tab_into_view(tab)

    def _scroll_tab_into_view(self, tab):
        if not self.get_mapped() or tab not in self._positions: return
        adjustment = self._axis_adjustment()
        current, page_size = adjustment.get_value(), adjustment.get_page_size()
        position = self._position_of(tab)
        width = self._widths.get(tab, self._tab_main_size(tab))
        padding = max(0.0, min(width, page_size - width) / 2.0)
        target = current
        if position - self.TAB_SPACING < current: target = position - padding
        elif position + width + self.TAB_SPACING > current + page_size: target = position + width + padding - page_size
        target = max(adjustment.get_lower(), min(target, adjustment.get_upper() - page_size))
        if abs(target - current) >= 1.0: self._scroll_to(target)

    def _scroll_to(self, target):
        adjustment = self._axis_adjustment()
        self._stop_animation(self._scroll_animation)
        self._scroll_animation, self._scroll_target = None, target
        if not self._animations_enabled(): adjustment.set_value(target)
        else: self._scroll_animation = self._animate(adjustment.get_value(), target, self.SCROLL_ANIMATION_DURATION, adjustment.set_value, self._clear_scroll_animation)

    def _on_scroll(self, controller, dx, dy):
        delta = self._axis(dx, dy) if abs(self._axis(dx, dy)) > .001 else self._axis(dy, dx)
        adjustment = self._axis_adjustment()
        page_size = max(0.0, adjustment.get_page_size())
        unit = min(page_size ** (2.0 / 3.0), page_size / 2.0)
        if abs(delta) < .001 or unit <= 0: return False
        if self._horizontal and self.get_direction() == Gtk.TextDirection.RTL: delta = -delta
        current = self._scroll_target if self._scroll_animation else adjustment.get_value()
        self._scroll_to(max(adjustment.get_lower(), min(current + delta * unit, adjustment.get_upper() - page_size)))
        return True

    def _stop_reflow(self):
        for animation in self._animations.values(): self._stop_animation(animation)
        self._animations.clear()
        for tab in self._tabs:
            if tab != self._drag_tab: tab._reorder_offset = 0.0
        self.queue_allocate()

    def _animate_reflow(self, old_positions, immediate=False):
        items = self._layout_items()
        if not self.get_mapped() or not self._animations_enabled() or any(getattr(item, "_appearance_progress", 1.0) < .999 for item in items):
            self._stop_reflow()
            return
        targets = {}
        start = self.TAB_SPACING
        for item, size in zip(items, self._planned_widths(items)):
            targets[item] = start
            start += max(0, size + self.TAB_SPACING)
        for tab in self._tabs:
            if tab == self._drag_tab or tab not in targets: continue
            offset = old_positions.get(tab, getattr(tab, "_drop_start_position", targets[tab])) - targets[tab]
            self._stop_animation(self._animations.pop(tab, None))
            tab._reorder_offset = 0.0 if immediate or abs(offset) < .5 else offset
            if tab._reorder_offset:
                self._animations[tab] = self._animate(offset, 0.0, self.REORDER_ANIMATION_DURATION, tab._set_tab_offset)
        self.queue_allocate()

    def _index_at(self, coordinate):
        tabs = [tab for tab in self._tabs if tab not in (self._drag_tab, self._external_widget)]
        return next((index for index, tab in enumerate(tabs) if coordinate < self._position_of(tab, index) + self._widths.get(tab, self._tab_main_size(tab)) / 2.0), len(tabs))

    def _pick_tab(self, x, y):
        widget = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if widget and not isinstance(widget, TabWidget) and not isinstance(widget, Gtk.Button):
            widget = widget.get_ancestor(TabWidget)
        if isinstance(widget, TabWidget): return widget if widget in self._tabs else None
        coordinate = self._axis(x, y) + self._axis_adjustment().get_value()
        return next((tab for tab in self._tabs if 0 <= coordinate - self._position_of(tab) <= self._widths.get(tab, self._slot_size)), None)

    def _update_reorder_index(self, immediate=False):
        tab, tabs = self._drag_tab, self._drag_base_tabs
        if tab not in tabs: return
        old_positions = self._visual_positions()
        index = max(0, min(len(tabs) - 1, self._drag_index))
        pointer = self._drag_pointer
        if abs(pointer - self._drag_last_pointer) > .5: self._drag_direction = 1 if pointer > self._drag_last_pointer else -1
        self._drag_last_pointer = pointer
        left = pointer - self._drag_offset
        if self._drag_direction > 0:
            while index < len(tabs) - 1 and self._drag_base_positions.get(tabs[index + 1], 0.0) + self._drag_base_widths.get(tabs[index + 1], self._tab_main_size(tabs[index + 1])) / 2.0 < left + self._drag_width + self.TAB_SPACING: index += 1
        elif self._drag_direction < 0:
            while index > 0 and self._drag_base_positions.get(tabs[index - 1], 0.0) + self._drag_base_widths.get(tabs[index - 1], self._tab_main_size(tabs[index - 1])) / 2.0 > left - self.TAB_SPACING: index -= 1
        if index == self._drag_index:
            if immediate: self._stop_reflow()
            return
        self._drag_index = max(0, min(len(self._tabs) - 1, index))
        self._animate_reflow(old_positions, immediate)

    def _gesture_drag_begin(self, gesture, x, y):
        self._pressed_tab = self._pick_tab(x, y)
        self._start_x, self._start_y = x, y
        if self._pressed_tab: self._pressed_tab._drag_snapshot = Gtk.WidgetPaintable.new(self._pressed_tab).get_current_image()

    def _gesture_drag_update(self, gesture, dx, dy):
        tab = self._pressed_tab
        if not tab or not tab.page or not self.view: return
        x, y = self._start_x + dx, self._start_y + dy
        if not self._drag_tab:
            if max(abs(dx), abs(dy)) < max(1, self.get_settings().get_property("gtk-dnd-drag-threshold")): return
            self._start_internal_reorder(tab, self._start_x, self._start_y)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._drag_local_main = self._axis(x, y)
        self._drag_pointer = self._drag_local_main + self._axis_adjustment().get_value()
        if not self.pinned and self.view.get_n_pages() > 1 and self._outside_reorder_bounds(x, y):
            self._restore_local_reorder_to_source(tab)
            if self._begin_external_drag(gesture, x, y):
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                self._pressed_tab = None
                return
        self._route_same_bar_reorder(tab, x, y)
        self.queue_allocate()

    def _route_same_bar_reorder(self, tab, x, y):
        bar_x, bar_y = self._point(self, self.bar, x, y)
        target = self.bar._drop_box_at(bar_x, bar_y)
        target_x, target_y = self._point(self.bar, target, bar_x, bar_y)
        if self._target_box not in (None, self, target): self._target_box._clear_drop_placeholder()
        self._target_box = target
        if target != self:
            target._update_external_drop(self, target_x, target_y)
            self._stop_autoscroll()
            return
        tab.set_opacity(1.0)
        self._reparent(tab, self)
        self._drag_local_main = self._axis(target_x, target_y)
        self._drag_pointer = self._drag_local_main + self._axis_adjustment().get_value()
        self._update_reorder_index()
        self._start_autoscroll()
        self.queue_allocate()

    def _restore_local_reorder_to_source(self, tab):
        if self._target_box not in (None, self): self._target_box._clear_drop_placeholder()
        self._reparent(tab, self)
        tab.set_opacity(1.0)
        tab.add_css_class("dragging")
        self._target_box = self

    def _finish_local_cross_box_reorder(self, tab, target, x, y):
        old_positions = self._visual_positions()
        target._receive_tab(self, x, y)
        target._clear_drop_placeholder()
        self._end_reorder()
        self._stop_autoscroll()
        self._animate_reflow(old_positions)
        self.bar._receiving_widget = None
        self.bar._sync_order()
        self.bar._apply_selection_styles(tab.page)
        self.queue_resize()

    def _start_internal_reorder(self, tab, x, y):
        old_positions = self._visual_positions()
        self._drag_base_tabs, self._drag_base_positions, self._drag_base_widths = list(self._tabs), dict(self._positions), dict(self._widths)
        self._drag_tab = tab
        self._drag_index = self._tabs.index(tab)
        self._drag_width = self._tab_main_size(tab)
        self._drag_local_main = self._axis(x, y)
        self._drag_pointer = self._drag_last_pointer = self._drag_local_main + self._axis_adjustment().get_value()
        self._drag_direction = 0
        self._drag_offset = self._drag_pointer - self._positions.get(tab, self.TAB_SPACING + self._drag_index * (self._slot_size + self.TAB_SPACING))
        tab._drag_hotspot = (self._axis(self._drag_offset, x), self._axis(y, self._drag_offset))
        self._reorder_placeholder = Gtk.Box(css_classes=["tab-placeholder"])
        self._reorder_placeholder.set_parent(self)
        tab.set_opacity(1.0)
        tab.add_css_class("dragging")
        self._target_box = self
        self.view.set_selected_page(tab.page)
        self._sync_child_order()
        self._animate_reflow(old_positions)

    def _end_reorder(self):
        if self._reorder_placeholder and self._reorder_placeholder.get_parent() == self: self._reorder_placeholder.unparent()
        self._drag_tab.remove_css_class("dragging")
        self._reorder_placeholder = self._drag_tab = self._target_box = None
        self._drag_index = -1

    def _outside_reorder_bounds(self, x, y):
        threshold = max(1, self.get_settings().get_property("gtk-dnd-drag-threshold")) * 4
        x, y = self._point(self, self.bar, x, y)
        return x < -threshold or y < -threshold or x > self.bar.get_width() + threshold or y > self.bar.get_height() + threshold

    def _begin_external_drag(self, gesture, x, y):
        tab, view = self._drag_tab, self.view
        if not tab or not tab.page: return False
        page, native, device = tab.page, self.get_native(), gesture.get_current_event_device()
        if not native or not native.get_surface() or not device: return False
        success, point = self.compute_point(native, Graphene.Point().init(float(x - tab._drag_hotspot[0]), float(y - tab._drag_hotspot[1])))
        if not success: return False
        content = Gdk.ContentProvider.new_for_value(GObject.Value(page.__gtype__, page))
        self._staging = type(view)()
        self._external_widget, self._external_page = tab, page
        self._origin_index, self._origin_pinned = self._page_position(view, page), page.get_pinned()
        self.bar._sync_frozen = True
        view.transfer_page(page, self._staging, self._staging.get_n_pinned_pages() if page.get_pinned() else self._staging.get_n_pages())
        drag = Gdk.Drag.begin(native.get_surface(), device, content, Gdk.DragAction.MOVE, round(point.x), round(point.y))
        if not drag:
            self._restore_staged_page()
            self.bar._sync_order()
            self.bar._receiving_widget = self._external_widget = None
            return False
        self._external_drag, TabBox._dragging = drag, self
        self._external_result = self._detach_requested = False
        self._target_box = None
        self.bar._active_drag_widget = tab
        old_positions = self._visual_positions()
        self._end_reorder()
        tab.add_css_class("dragging")
        if tab in self._tabs: self._tabs.remove(tab)
        tab.set_opacity(0.0)
        if tab.get_parent() == self: tab.unparent()
        self._create_drag_icon(drag, tab)
        drag.connect("drop-performed", self._external_drop_performed)
        drag.connect("dnd-finished", self._external_dnd_finished)
        drag.connect("cancel", self._external_cancelled)
        self.bar._sync_frozen = False
        self.bar._sync_order()
        self.bar.box.queue_resize()
        self.bar.pinned_box.queue_resize()
        self._animate_reflow(old_positions)
        self._stop_autoscroll()
        return True

    def _create_drag_icon(self, drag, tab):
        picture = self._picture = self._snapshot_picture(tab, ["tab-drag-icon", "dragging"])
        width, height = max(1, picture.get_paintable().get_intrinsic_width()), max(1, picture.get_paintable().get_intrinsic_height())
        picture.set_halign(Gtk.Align.START)
        picture.set_size_request(width, height)
        self._icon = Gtk.DragIcon.get_for_drag(drag)
        self._icon.set_child(picture)
        drag.set_hotspot(max(0, min(width, int(tab._drag_hotspot[0]))), max(0, min(height, int(tab._drag_hotspot[1]))))

    def _set_icon_visible(self, visible):
        if not self._icon: return
        visible = bool(visible and not self._external_result)
        self._icon.set_properties(child=self._picture if visible else None, visible=visible)
        self._icon.queue_draw()

    def _restore_staged_page(self):
        tab, page, view, bar = self._external_widget, self._external_page, self.view, self.bar
        bar._sync_frozen, bar._receiving_widget = True, tab
        if self._page_position(self._staging, page) >= 0:
            self._staging.transfer_page(page, view, max(0, min(self._origin_index, view.get_n_pages())))
        if self._page_position(view, page) >= 0:
            if page.get_pinned() != self._origin_pinned: view.set_page_pinned(page, self._origin_pinned)
            view.reorder_page(page, max(0, min(self._origin_index, view.get_n_pages() - 1)))
            view.set_selected_page(page)
            tab.bar = bar
        bar._sync_frozen = False

    def _gesture_drag_end(self, gesture, dx, dy):
        tab = self._drag_tab
        if tab:
            x, y = self._start_x + dx, self._start_y + dy
            if not self._outside_reorder_bounds(x, y): self._route_same_bar_reorder(tab, x, y)
            target = self._target_box
            if target and target != self:
                self._finish_local_cross_box_reorder(tab, target, *self._point(self.bar, target, *self._point(self, self.bar, x, y)))
            else: self._finish_internal_reorder()
        self._pressed_tab = None
        self._stop_autoscroll()

    def _gesture_drag_cancelled(self, gesture, sequence):
        if self._drag_tab:
            self._restore_local_reorder_to_source(self._drag_tab)
            self._cancel_internal_reorder()
        self._pressed_tab = None

    def _external_drop_performed(self, drag):
        if not self._external_result: self._detach_requested = True

    def _external_dnd_finished(self, drag):
        if self._external_drag != drag: return
        self._finish_external_drag(self._external_result or self._detach_requested and self._detach_into_new_window())

    def _external_cancelled(self, drag, reason):
        if self._external_drag == drag: self._finish_external_drag(reason == Gdk.DragCancelReason.NO_TARGET and self._detach_into_new_window())
        return True

    def _set_external_page_owner(self, in_source_bar):
        tab, bar, view, staging = self._external_widget, self.bar, self.view, self._staging
        if not tab: return
        page = self._external_page
        owned = self._page_position(view, page) >= 0
        if in_source_bar:
            box = bar.pinned_box if page.get_pinned() else bar.box
            needs_sync = bar._page_widgets.get(page) != tab or tab not in box._tabs or tab.get_parent() != box
            if not owned:
                if self._page_position(staging, page) < 0: return
                bar._sync_frozen, bar._receiving_widget = True, tab
                staging.transfer_page(page, view, max(0, min(self._origin_index, view.get_n_pages())))
                needs_sync = True
            if view.get_selected_page() != page: view.set_selected_page(page)
            bar._sync_frozen = False
            if needs_sync:
                bar._receiving_widget = tab
                bar._sync_order()
                bar._receiving_widget = None
            bar._apply_selection_styles(page)
            tab.add_css_class("dragging")
        elif owned:
            bar._sync_frozen, bar._receiving_widget = True, tab
            view.transfer_page(page, staging, staging.get_n_pinned_pages() if page.get_pinned() else staging.get_n_pages())
            bar._sync_frozen = False
            bar._sync_order()
            bar._receiving_widget = None

    def _after_leave(self):
        if self._external_widget and not self._external_result:
            if not self._target_box or self._target_box.bar != self.bar: self._set_external_page_owner(False)
            self._set_icon_visible(not self._target_box)

    def _detach_into_new_window(self):
        page = self._external_page
        new_view = self.view.emit("create-window")
        if not new_view: return False
        owner = self._staging if self._page_position(self._staging, page) >= 0 else self.view
        owner.transfer_page(page, new_view, new_view.get_n_pinned_pages() if page.get_pinned() else new_view.get_n_pages())
        self._external_result = True
        return True

    def _finish_external_drag(self, success):
        tab, drag, bar = self._external_widget, self._external_drag, self.bar
        if not tab: return
        bars = dict.fromkeys((bar, tab.bar))
        TabBox._dragging = None
        self._stop_autoscroll()
        if not success: self._restore_staged_page()
        if self._target_box: self._target_box._clear_drop_placeholder()
        self._set_icon_visible(False)
        tab.set_opacity(1.0)
        tab.remove_css_class("dragging")
        if not success: tab.bar = bar
        self._external_widget = self._external_page = self._external_drag = self._staging = self._icon = self._picture = self._target_box = None
        self._external_result = False
        for item in bars: item._sync_frozen = False
        for item in bars: item._sync_order()
        for item in bars:
            item._receiving_widget = None
            if item.view: item._apply_selection_styles(item.view.get_selected_page())
        bar._active_drag_widget = None
        if not tab.get_parent() and all(tab not in item._page_widgets.values() for item in bars):
            tab.unbind()
            tab.page = None
        self.queue_resize()
        if drag: drag.drop_done(bool(success))

    def _finish_internal_reorder(self):
        tab = self._drag_tab
        if not tab: return
        old_positions = self._visual_positions()
        page, index = tab.page, max(0, min(len(self._tabs) - 1, self._drag_index))
        self._end_reorder()
        self._sync_child_order()
        self._pending_positions = old_positions
        if page and self.view:
            position = index if self.pinned else self.view.get_n_pinned_pages() + index
            position = max(0, min(self.view.get_n_pages() - 1, position))
            self.bar._sync_frozen = True
            self.view.reorder_page(page, position)
            self.bar._sync_frozen = False
            if self._page_position(self.view, page) == position: self.bar._sync_order()
        if self._pending_positions != None:
            positions, self._pending_positions = self._pending_positions, None
            self._animate_reflow(positions)
        self._stop_autoscroll()
        self.queue_resize()

    def _cancel_internal_reorder(self):
        tab = self._drag_tab
        if not tab: return
        old_positions = self._visual_positions()
        self._restore_local_reorder_to_source(tab)
        self._end_reorder()
        self._sync_child_order()
        self._animate_reflow(old_positions)
        self._stop_autoscroll()
        self.bar._sync_order()
        self.queue_allocate()

    def _update_external_drop(self, source, x, y):
        tab = source._drag_tab or source._external_widget
        if not tab or not self.view: return 0
        page = tab.page
        same_bar = source.bar == self.bar
        if same_bar:
            tab.add_css_class("dragging")
            if source._external_widget == tab:
                source._set_external_page_owner(True)
                if self._page_position(source.view, page) >= 0: tab.set_opacity(0.0)
        else: source._set_external_page_owner(False)
        source._set_icon_visible(False)
        if source._target_box not in (None, self): source._target_box._clear_drop_placeholder()
        source._target_box = self
        if source._drag_tab == tab: tab.set_opacity(1.0 if same_bar else 0.0)
        new_session = not self._preview or self._preview._page != page
        if new_session: self._create_preview(tab)
        for widget in (self._preview, self._preview._source_tab): TabWidget._toggle(widget, "dragging", same_bar)
        old_positions = self._visual_positions()
        old_index = self._drop_index
        self._drop_source, self._drop_source_widget = source, tab
        self._drop_local_main = self._axis(x, y)
        self._drop_pointer = self._drop_local_main + self._axis_adjustment().get_value()
        if new_session:
            self._drop_base_tabs = [item for item in self._tabs if item != tab]
            self._drop_base_positions, self._drop_base_widths = self._baseline_positions(self._drop_base_tabs)
            self._drop_direction, self._drop_last_pointer = 0, self._drop_pointer
            center = self._drop_pointer - self._drop_hotspot(tab) + self._drop_tab_width(tab) / 2.0
            self._drop_index = sum(self._drop_base_positions[item] + self._drop_base_widths[item] / 2.0 < center for item in self._drop_base_tabs)
        else: self._update_drop_index()
        if not self._drop_placeholder:
            self._drop_placeholder = Gtk.Box(css_classes=["tab-placeholder", "tab-drop-placeholder"])
            self._drop_placeholder._appearance_progress = 0.0
            self._drop_placeholder.set_parent(self)
            self._animate_insertion(self._drop_placeholder)
        self._sync_child_order()
        if new_session or old_index != self._drop_index: self._animate_reflow(old_positions)
        self._start_autoscroll()
        self.queue_resize()
        return Gdk.DragAction.MOVE

    def _create_preview(self, tab):
        self._clear_drop_placeholder()
        preview = self._snapshot_picture(tab, ["tab-reorder-preview"])
        preview._page, preview._drag_hotspot, preview._size, preview._capture_id = tab.page, tab._drag_hotspot, None, 0
        source = preview._source_tab = TabWidget(self.bar, tab.page, css_classes=["tab"])
        source.set_properties(can_target=False, focusable=False)
        source.set_selected(True)
        source.set_parent(self)
        preview.set_parent(self)
        self._preview = preview

    def _baseline_positions(self, tabs):
        if all(tab in self._positions and tab in self._widths for tab in tabs):
            return {tab: self._positions[tab] for tab in tabs}, {tab: self._widths[tab] for tab in tabs}
        items = self._layout_items()
        items += [tab for tab in tabs if tab not in items]
        main_size = self._axis(self.get_width(), self.get_height())
        if main_size <= 0: main_size = max(1, self._content_size, len(items) * self.PREFERRED_TAB_WIDTH)
        positions, widths = {}, {}
        start = self.TAB_SPACING
        for item, size in zip(items, self._size_plan(items, main_size)[0]):
            if item in tabs: positions[item], widths[item] = start, max(0, size)
            start += max(0, size + self.TAB_SPACING)
        return positions, widths

    def _drop_tab_width(self, tab): return max(1, self._axis(tab.get_width(), tab.get_height()) or self._slot_size)

    def _drop_hotspot(self, tab): return self._axis(*tab._drag_hotspot)

    def _drop_motion(self, target, x, y): return self._update_external_drop(TabBox._dragging, x, y) if TabBox._dragging else 0

    def _drop_leave(self, target):
        self._clear_drop_placeholder()
        if TabBox._dragging: Task.invoke(TabBox._dragging._after_leave)

    def _drop(self, target, value, x, y):
        source = TabBox._dragging
        if not source or not source._external_widget or not self.view: return False
        if self._preview and self._preview._page == source._external_page:
            self._drop_local_main = self._axis(x, y)
            self._drop_pointer = self._drop_local_main + self._axis_adjustment().get_value()
            self._update_drop_index()
        self._receive_tab(source, x, y)
        Task.invoke(source._finish_committed_drag, source._external_drag)
        return True

    def _finish_committed_drag(self, drag):
        if self._external_drag == drag: self._finish_external_drag(True)

    def _clear_drop_placeholder(self):
        preview, placeholder, source = self._preview, self._drop_placeholder, self._drop_source
        if placeholder:
            self._stop_animation(self._appearance_animations.pop(placeholder, None))
            if placeholder.get_parent() == self and placeholder._appearance_progress > .001 and self.get_mapped() and self._animations_enabled():
                self._close_item(placeholder, max(0, self._drop_index))
            elif placeholder.get_parent() == self: placeholder.unparent()
        if preview:
            preview.unparent()
            preview.set_paintable(None)
            preview._source_tab.unbind()
            preview._source_tab.page = None
            preview._source_tab.unparent()
        if source and source._target_box == self:
            source._target_box = source if source._drag_tab else None
            if source._drag_tab: source._drag_tab.set_opacity(1.0)
        self._preview = self._drop_placeholder = self._drop_source = self._drop_source_widget = None
        self._drop_index = -1
        if not self._drag_tab: self._stop_autoscroll()
        self._animate_reflow(self._visual_positions())
        self.queue_resize()

    def _receive_tab(self, source, x, y):
        tab = source._drag_tab or source._external_widget
        page, external = tab.page, source._external_widget == tab
        owner = source._staging if external and self._page_position(source._staging, page) >= 0 else source.view
        source_bar, target_bar = source.bar, self.bar
        index = max(0, self._drop_index if self._preview and self._preview._page == page else self._index_at(self._axis(x, y) + self._axis_adjustment().get_value()))
        positions = self._visual_positions()
        tab._drop_start_position = positions[tab] if tab in positions else self._drop_pointer - self._drop_hotspot(tab)
        target_bar._receiving_widget = tab
        source_bar._sync_frozen = target_bar._sync_frozen = True
        tab.bar = target_bar
        if owner != self.view:
            owner.transfer_page(page, self.view, self.view.get_n_pinned_pages() if self.pinned else self.view.get_n_pages())
        if page.get_pinned() != self.pinned: self.view.set_page_pinned(page, self.pinned)
        pinned_count = self.view.get_n_pinned_pages()
        position = min(index, pinned_count - 1) if self.pinned else min(pinned_count + index, self.view.get_n_pages() - 1)
        self.view.reorder_page(page, max(0, position))
        self.view.set_selected_page(page)
        target_bar._apply_selection_styles(page)
        if external:
            source._external_result = True
            source._set_icon_visible(False)
        source_bar._sync_frozen = target_bar._sync_frozen = False
        source_bar._sync_order()
        if target_bar != source_bar: target_bar._sync_order()
        tab.set_opacity(1.0)
        tab.remove_css_class("dragging")
        target_bar._apply_selection_styles(self.view.get_selected_page())

    def _start_autoscroll(self):
        if self._autoscroll_tick_id or not self.get_mapped(): return
        self._autoscroll_time = self.get_frame_clock().get_frame_time()
        self._autoscroll_tick_id = self.add_tick_callback(self._autoscroll_tick)

    def _stop_autoscroll(self):
        if self._autoscroll_tick_id: self.remove_tick_callback(self._autoscroll_tick_id)
        self._autoscroll_tick_id = 0

    def _autoscroll_tick(self, widget, frame_clock):
        tab = self._drag_tab or self._preview
        if not tab:
            self._autoscroll_tick_id = 0
            return False
        width = max(1, self._widths.get(tab, tab.get_width() or self._slot_size))
        x = self._drag_pointer - self._drag_offset - self.TAB_SPACING if self._drag_tab else self._drop_pointer - width / 2
        area = max(1.0, width / 2.0)
        x = max(area, min(x, max(self._content_size, width + area * 2) - width - area))
        adjustment = self._axis_adjustment()
        value, page_size = adjustment.get_value(), adjustment.get_page_size()
        start, end = value + area, value + page_size - width - area
        factor = -(start - x) / area if x < start else (x - end) / area if x > end else 0.0
        factor = max(-1.0, min(1.0, factor)) ** 3
        now = frame_clock.get_frame_time()
        elapsed = max(0, now - self._autoscroll_time) / 1000.0
        self._autoscroll_time = now
        if abs(factor) > .000001:
            raw = factor * elapsed * self.AUTOSCROLL_SPEED
            offset = int(raw) + (raw > int(raw)) - (raw < int(raw))
            self._autoscrolling = True
            adjustment.set_value(max(adjustment.get_lower(), min(value + offset, adjustment.get_upper() - page_size)))
            if self._drag_tab:
                self._drag_pointer = self._drag_local_main + adjustment.get_value()
                self._update_reorder_index(True)
            else:
                self._drop_pointer = self._drop_local_main + adjustment.get_value()
                self._update_drop_index(True)
            self._autoscrolling = False
        self.queue_allocate()
        return True

    def _update_drop_index(self, immediate=False):
        if not self._preview: return
        tabs, positions, widths = self._drop_base_tabs, self._drop_base_positions, self._drop_base_widths
        pointer = self._drop_pointer
        if abs(pointer - self._drop_last_pointer) > .5: self._drop_direction = 1 if pointer > self._drop_last_pointer else -1
        self._drop_last_pointer = pointer
        moving = self._drop_source_widget
        left = pointer - self._drop_hotspot(moving)
        right = left + self._drop_tab_width(moving)
        index = max(0, min(len(tabs), self._drop_index))
        if self._drop_direction > 0:
            while index < len(tabs) and right + self.TAB_SPACING > positions[tabs[index]] + widths[tabs[index]] / 2.0: index += 1
        elif self._drop_direction < 0:
            while index > 0 and left - self.TAB_SPACING < positions[tabs[index - 1]] + widths[tabs[index - 1]] / 2.0: index -= 1
        else: index = sum(positions[tabs[position]] + widths[tabs[position]] / 2.0 < (left + right) / 2.0 for position in range(len(tabs)))
        if index == self._drop_index:
            if immediate: self._stop_reflow()
            return
        old_positions = self._visual_positions()
        self._drop_index = index
        self._animate_reflow(old_positions, immediate)

    def abort_external_drag(self):
        if self._external_widget: self._finish_external_drag(False)

    def do_dispose(self):
        self._stop_autoscroll()
        self.abort_external_drag()
        for animation in (self._scroll_animation, *self._animations.values(), *self._appearance_animations.values()): self._stop_animation(animation)
        self._animations.clear()
        self._appearance_animations.clear()
        self._closing.clear()
        for adjustment, handlers in self._adjustment_handlers.values():
            for handler in handlers: adjustment.disconnect(handler)
        self._adjustment_handlers.clear()
        self._tabs = []
        while child := self.get_first_child():
            if isinstance(child, TabWidget): child.unbind()
            child.unparent()

class TabBar(Object, Gtk.Revealer):
    autohide = GObject.Property(type=bool, default=True)
    orientation = GObject.Property(type=Gtk.Orientation, default=Gtk.Orientation.HORIZONTAL)

    @GObject.Property(type=GObject.Object)
    def view(self): return getattr(self, "_view", None)

    @view.setter
    def view(self, value):
        old = self.view
        if old == value: return
        self._view = value
        if getattr(self, "_ready", False): self._replace_view(old, value)

    def __init__(self, view=None, **kwargs):
        kwargs.setdefault("css_name", "tabbar")
        kwargs.setdefault("transition_type", Gtk.RevealerTransitionType.SLIDE_DOWN)
        kwargs.setdefault("transition_duration", 200)
        kwargs.setdefault("child", Gtk.Box())
        super().__init__(**kwargs)
        self._context_menu = Gtk.PopoverMenu(halign=Gtk.Align.START, has_arrow=False, position=Gtk.PositionType.BOTTOM)
        self._context_menu.set_parent(self)
        self._ready = self._sync_frozen = False
        self._view = self._receiving_widget = self._active_drag_widget = self._pressed_tab = None
        self._view_handlers = []
        self._page_widgets = {}
        self.pinned_box = TabBox(self, pinned=True, expand_tabs=False, css_classes=["pinned-tabbox"])
        self.box = TabBox(self, expand_tabs=True, css_classes=["tabbox-normal"])
        for i in (self.pinned_box, self.box, self.get_child()): self.bind_property("orientation", i, "orientation", SYNC_BIND)
        windows = []
        for box, natural in ((self.pinned_box, True), (self.box, False)):
            window = ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.EXTERNAL, vscrollbar_policy=Gtk.PolicyType.EXTERNAL, propagate_natural_width=natural, propagate_natural_height=natural, kinetic_scrolling=True)
            scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES | Gtk.EventControllerScrollFlags.KINETIC, propagation_phase=Gtk.PropagationPhase.CAPTURE)
            scroll.connect("scroll", box._on_scroll)
            window.add_controller(scroll)
            self.get_child().append(window)
            windows.append(window)
        self.pinned_scrolled_window, self.scrolled_window = windows
        self.pinned_scrolled_window.get_child().bind_property("orientation", self.pinned_scrolled_window, "hexpand", DEFAULT_BIND, invert_bool_bind)
        self.pinned_scrolled_window.get_child().bind_property("orientation", self.pinned_scrolled_window, "vexpand", DEFAULT_BIND, bool_bind)
        self.scrolled_window.get_child().bind_property("orientation", self.pinned_scrolled_window, "hexpand", DEFAULT_BIND, bool_bind)
        self.scrolled_window.get_child().bind_property("orientation", self.pinned_scrolled_window, "vexpand", DEFAULT_BIND, invert_bool_bind)
        click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", self._tab_pressed)
        click.connect("released", self._tab_released)
        self.add_controller(click)
        self.connect("notify::autohide", self._update_autohide)
        self._ready = True
        if view: self.view = view

    def _replace_view(self, old, view):
        for box in (self.pinned_box, self.box):
            box.abort_external_drag()
            box._clear_drop_placeholder()
            box._cancel_internal_reorder()
        for obj, handler in self._view_handlers: obj.disconnect(handler)
        for page in list(self._page_widgets): self._release_page(page)
        for box in (self.pinned_box, self.box):
            box.view = view
            box._set_drop_page_type()
        signals = ("page-attached", "page-detached", "page-reordered", "notify::selected-page", "notify::n-pages", "notify::n-pinned-pages", "notify::is-transferring-page", "notify::default-icon")
        self._view_handlers = [(view, view.connect(signal, self._view_changed)) for signal in signals] if view else []
        self._sync_order()

    def _view_changed(self, *_):
        if not self._sync_frozen: self._sync_order()

    def _apply_selection_styles(self, page):
        widgets = [*self._page_widgets.values(), self._active_drag_widget]
        for box in (self.pinned_box, self.box): widgets += [*box._tabs, box._external_widget, box._drag_tab]
        for widget in set(widgets) - {None}: widget.set_selected(widget.page == page)

    def _sync_order(self):
        view = self.view
        pages = [view.get_nth_page(index) for index in range(view.get_n_pages())] if view else []
        for page in list(self._page_widgets):
            if page not in pages: self._release_page(page)
        entering = []
        for page in pages:
            if page in self._page_widgets:
                self._page_widgets[page]._update_icon()
                continue
            widget = next((item for item in (self._receiving_widget, self._active_drag_widget) if item and item.page == page), None)
            if not widget:
                widget = TabWidget(self, page)
                widget._animate_on_insert, widget._appearance_progress = True, 0.0
                entering.append(widget)
            else:
                if isinstance(widget.get_parent(), TabBox): widget.get_parent()._finish_appearance(widget)
                widget._appearance_progress = 1.0
                widget.set_can_target(True)
            widget.set_opacity(1.0)
            widget.bar, widget.page = self, page
            self._page_widgets[page] = widget
        pinned_count = view.get_n_pinned_pages() if view else 0
        self.pinned_box.set_tabs([self._page_widgets[page] for page in pages[:pinned_count]])
        self.box.set_tabs([self._page_widgets[page] for page in pages[pinned_count:]])
        for widget in entering: (self.pinned_box if widget.page.get_pinned() else self.box)._animate_insertion(widget)
        selected = view.get_selected_page() if view else None
        self.pinned_box.select_page(selected)
        self.box.select_page(selected)
        self._apply_selection_styles(selected)
        self._update_autohide()
        self.queue_resize()

    def _release_page(self, page):
        widget = self._page_widgets.pop(page, None)
        if not widget: return
        transferring = widget in (self._active_drag_widget, self._receiving_widget) or bool(self.view and self.view.get_is_transferring_page())
        animated = [box.detach_page(page, widget, animate=not transferring) for box in (self.pinned_box, self.box)]
        if not any(animated) and not transferring: widget.unbind()

    def _update_autohide(self, *_):
        view = self.view
        revealed = bool(view and (not self.autohide or view.get_n_pages() > 1 or view.get_n_pinned_pages() > 0 or view.get_is_transferring_page()))
        if self.get_reveal_child() != revealed: self.set_reveal_child(revealed)

    def _tab_at(self, x, y):
        widget = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if widget and not isinstance(widget, TabWidget):
            widget = widget.get_ancestor(TabWidget)
        return widget

    def _tab_pressed(self, gesture, n_press, x, y):
        self._pressed_tab = self._tab_at(x, y)
        if self._pressed_tab and self.view and gesture.get_current_button() == Gdk.BUTTON_SECONDARY: self._popup_tab_menu(self._pressed_tab, x, y)
        if self._pressed_tab and self.view and gesture.get_current_button() == Gdk.BUTTON_MIDDLE: gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _tab_released(self, gesture, n_press, x, y):
        tab, pressed = self._tab_at(x, y), self._pressed_tab
        self._pressed_tab = None
        if not tab or not self.view or not tab.page: return
        button = gesture.get_current_button()
        if button == Gdk.BUTTON_PRIMARY: self.view.set_selected_page(tab.page)
        if button == Gdk.BUTTON_MIDDLE and tab == pressed: self.view.close_page(tab.page)

    def _popup_tab_menu(self, tab, x, y):
        view = self.view
        if not view or not view.get_menu_model(): return False
        view.emit("setup-menu", tab.page)
        if self._context_menu: self._context_menu.popdown()
        self._context_menu.set_menu_model(view.get_menu_model())
        area = Gdk.Rectangle()
        area.x, area.y, area.width, area.height = round(x), round(y), 1, 1
        self._context_menu.set_pointing_to(area)
        self._context_menu.popup()
        return True

    def _drop_box_at(self, x, y):
        widget = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if widget and not isinstance(widget, TabBox):
            widget = widget.get_ancestor(TabBox)
        if widget: return widget
        horizontal = self.orientation == Gtk.Orientation.HORIZONTAL
        limit = self.pinned_scrolled_window.get_width() if horizontal else self.pinned_scrolled_window.get_height()
        return self.pinned_box if (x if horizontal else y) < limit else self.box

    def do_dispose(self):
        for box in (self.pinned_box, self.box): box.do_dispose()
        for obj, handler in self._view_handlers: obj.disconnect(handler)
        if self._context_menu and self._context_menu.get_parent(): self._context_menu.unparent()
        for widget in self._page_widgets.values(): widget.unbind()
        self._view_handlers = []
        self._page_widgets = {}
        self._view = None
        if self.get_child(): self.set_child(None)

class DataTabView(TabView):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.connect("page-reordered", self.__class__.view_page_reordered)
        self.connect("page-attached", self.__class__.view_page_attached)
        self.connect("page-detached", self.__class__.view_page_detached)
        self.connect("notify::selected-page", self.__class__.view_page_changed)

    def restore(self, tab):
        c = []
        conds = []
        if issubclass(tab, DataWindowTab) or issubclass(tab, DataWindowTabViewTab):
            c.append("\"Window\" = ?")
            try:
                v = self.get_root().id
            except Exception as e:
                print("Tab:", "Restore", e)
                v = 1
            conds.append(v)
        if issubclass(tab, DataTabViewTab) or issubclass(tab, DataWindowTabViewTab):
            c.append("\"Tab View\" = ?")
            try:
                v = int(self.get_name())
            except Exception as e:
                print("Tab:", "Restore", e)
                v = 1
            conds.append(v)
        c = (" AND ".join(c) + " ORDER BY ID ASC").strip()
        return self.get_data().read(table=tab.table, conditions=c, conds=conds, return_dict=True, force_tuple=True)

    @staticmethod
    def get_data(): return App.default.data

    def sync_ids(self):
        for n, i in enumerate([i for i in self]):
            if isinstance(i, DataWindowTab) or isinstance(i, DataWindowTabViewTab):
                try:
                    v = self.get_root().id
                except Exception as e:
                    print("Tab:", "Sync IDs", e)
                    v = 1
                if i.window != v:
                    i.window = -v
            if isinstance(i, DataTabViewTab) or isinstance(i, DataWindowTabViewTab):
                try:
                    v = int(self.get_name())
                except Exception as e:
                    print("Tab:", "Sync IDs", e)
                    v = 1
                if i.tab_view != v:
                    i.tab_view = -v
            if i.id != n + 1:
                i.id = -(n + 1)
        for i in self:
            if (isinstance(i, DataWindowTab) or isinstance(i, DataWindowTabViewTab)) and 0 > i.window:
                i.window = -i.window
            if (isinstance(i, DataTabViewTab) or isinstance(i, DataWindowTabViewTab)) and 0 > i.tab_view:
                i.tab_view = -i.tab_view
            if 0 > i.id:
                i.id = -i.id

    @staticmethod
    def view_page_changed(self, p): return self.page_changed()

    def page_changed(self): return

    @staticmethod
    def view_page_reordered(self, page, _): return self.page_reordered()

    def page_reordered(self): return self.sync_ids()

    @staticmethod
    def view_page_attached(self, page, _): return self.page_attached(page)

    def page_attached(self, page):
        page.changing = True
        if page.id == 0:
            page.id = self.get_page_position(page) + 1
        if (isinstance(page, DataWindowTab) or isinstance(page, DataWindowTabViewTab)) and page.window == 0:
            try:
                v = self.get_root().id
            except Exception as e:
                print("Tab:", "Page Attached", e)
                v = 1
            page.window = v
        if (isinstance(page, DataTabViewTab) or isinstance(page, DataWindowTabViewTab)) and page.tab_view == 0:
            try:
                v = int(self.get_name())
            except Exception as e:
                print("Tab:", "Page Attached", e)
                v = 1
            page.tab_view = v
        page.changing = False
        self.sync_ids()
        if not page.exists: page.new()

    @staticmethod
    def view_page_detached(self, page, _): return self.page_detached(page)

    def page_detached(self, page):
        page.delete()
        page.changing = True
        page.id = 0
        if isinstance(page, DataWindowTab) or isinstance(page, DataWindowTabViewTab):
            page.window = 0
        if isinstance(page, DataTabViewTab) or isinstance(page, DataWindowTabViewTab):
            page.tab_view = 0
        page.changing = False
        return self.sync_ids()

class DataTab(TabPage):
    changing = GObject.Property(type=bool, default=False)

    @GObject.Property(nick="ID", type=int, default=1)
    def id(self): return getattr(self, "_id", 1)

    @id.setter
    def id(self, value):
        old = self.id if hasattr(self, "_id") else None
        if old == value: return
        if not self.changing and old != None: self.update("ID", value)
        self._id = value

    indexes = ["id"]

    table = "Tabs"

    def __init__(self, view=None, **kwargs):
        super().__init__(**kwargs)
        self.changing = True
        self.id = 0
        if isinstance(self, DataWindowTab) or isinstance(self, DataWindowTabViewTab):
            self.window = 0
        if isinstance(self, DataTabViewTab) or isinstance(self, DataWindowTabViewTab):
            self.tab_view = 0
        self.changing = False
        if view: view.add_page(self, view.get_selected_page()) if view.get_mapped() else view.append(self)
        for i in self.get_data_properties():
            i = getattr(self.__class__, i)
            should_connect = hasattr(i.fset, "__func__")
            if should_connect: self.connect(f"notify::{i.name}", self.__class__.changed)

    def get_condition(self):
        cond = "\"ID\" = ?"
        conds = [self.id]
        if isinstance(self, DataTabViewTab) or isinstance(self, DataWindowTabViewTab):
            cond = "\"Tab View\" = ? AND " + cond
            conds.insert(0, self.tab_view)
        if isinstance(self, DataWindowTab) or isinstance(self, DataWindowTabViewTab):
            cond = "\"Window\" = ? AND " + cond
            conds.insert(0, self.window)
        return cond, tuple(conds)

    @staticmethod
    def get_data(): return App.default.data

    def update(self, column, value):
        c, conds = self.get_condition()
        self.get_data().update(table=self.__class__.table, column=column, conditions=c, conds=conds, value=value)

    def delete(self):
        c, conds = self.get_condition()
        self.get_data().delete(table=self.__class__.table, conditions=c, conds=conds)

    def new(self):
        d = {}
        for i in self.__class__.get_data_properties():
            name = (i if isinstance(i, str) else i.name).replace("-", "_")
            prop = getattr(self.__class__, name, None)
            d[getattr(prop, "nick", None) or name.replace("_", " ").title()] = getattr(self, name)
        self.get_data().new(table=self.__class__.table, names=tuple(d.keys()), values=tuple(d.values()))

    @property
    def exists(self):
        c, conds = self.get_condition()
        return self.get_data().exists(table=self.__class__.table, conditions=c, conds=conds)

    @staticmethod
    def changed(self, p):
        if self.changing: return
        v = getattr(self, p.get_name().replace("-", "_"), None)
        p = p.get_nick() or p.get_name().replace("-", " ").title()
        self.update(p, v)

    @classmethod
    def get_data_properties(cls):
        l = [i for i in (cls.properties if hasattr(cls, "properties") else cls.list_properties())]
        if issubclass(cls, DataTabViewTab) or issubclass(cls, DataWindowTabViewTab):
            l = ["tab_view"] + l
        if issubclass(cls, DataWindowTab) or issubclass(cls, DataWindowTabViewTab):
            l = ["window"] + l
        if issubclass(cls, DataTab):
            l = ["id"] + l
        return l

class DataWindowTab(DataTab):
    @GObject.Property(nick="Window", type=int, default=1)
    def window(self): return getattr(self, "_window", 1)

    @window.setter
    def window(self, value):
        old = self.window if hasattr(self, "_window") else None
        if old == value: return
        if not self.changing and old != None: self.update("Window", value)
        self._window = value
    indexes = ["window", ("window", "id")]

class DataTabViewTab(DataTab):
    @GObject.Property(nick="Tab View", type=int, default=1)
    def tab_view(self): return getattr(self, "_tab_view", 1)

    @tab_view.setter
    def tab_view(self, value):
        old = self.tab_view if hasattr(self, "_tab_view") else None
        if old == value: return
        if not self.changing and old != None: self.update("Tab View", value)
        self._tab_view = value

    indexes = ["tab_view", ("tab_view", "id")]

class DataWindowTabViewTab(DataTab):
    @GObject.Property(nick="Window", type=int, default=1)
    def window(self): return getattr(self, "_window", 1)

    @window.setter
    def window(self, value):
        old = self.window if hasattr(self, "_window") else None
        if old == value: return
        if not self.changing and old != None: self.update("Window", value)
        self._window = value
    @GObject.Property(nick="Tab View", type=int, default=1)
    def tab_view(self): return getattr(self, "_tab_view", 1)

    @tab_view.setter
    def tab_view(self, value):
        old = self.tab_view if hasattr(self, "_tab_view") else None
        if old == value: return
        if not self.changing and old != None: self.update("Tab View", value)
        self._tab_view = value
    indexes = [("window", "tab_view"), ("window", "tab_view", "id")]

class DataWindow(Window):
    id = GObject.Property(type=int, nick="ID", default=1)
    indexes = ["id"]
    table = "Windows"
    properties_extra = {"Default Width": "DEFAULT 360", "Default Height": "DEFAULT 720"}

    def __init__(self, data=None, **kwargs):
        super().__init__(**kwargs)
        if data and "ID" in data:
            self.id = data["ID"]
        else:
            self.id = max((i.id for i in self.__class__.get_all() if not i == self), default=0) + 1
        if data:
            for i in self.get_data_properties():
                name = (i if isinstance(i, str) else i.name).replace("-", "_")
                if name == "id": continue
                prop = getattr(self.__class__, name, None)
                title = getattr(prop, "nick", None) or name.replace("_", " ").title()
                if title in data:
                    if hasattr(self, name): setattr(self, name, data[title])
                    elif self.find_property(name.replace("_", "-")): self.set_property(name.replace("_", "-"), data[title])
        else: self.set_properties(default_width=360, default_height=720)
        for i in self.get_data_properties():
            if hasattr(self, i):
                i = getattr(self.__class__, i)
                should_connect = hasattr(i.fset, "__func__")
                i = i.name
            elif self.find_property(i.replace("_", "-")):
                should_connect = True
            i = i.replace("_", "-")
            if should_connect: self.connect(f"notify::{i}", self.__class__.changed)
        if not self.get_data().exists(table=self.__class__.table, conditions="ID = ?", conds=(self.id, )):
            d = {}
            for i in self.get_data_properties():
                p = self.find_property(i)
                if hasattr(self, i):
                    v = getattr(self, i, None)
                    p = p.get_nick() or i.replace("_", " ").title()
                else:
                    v = self.get_property(p.get_name())
                    p = i.replace("_", " ").title()
                d[p] = v
            self.get_data().new(table=self.__class__.table, names=tuple(d.keys()), values=tuple(d.values()))

    def get_id(self): return self.id

    @staticmethod
    def changed(self, p):
        i = p.get_name().replace("-", "_")
        if hasattr(self, i):
            v = getattr(self, i, None)
            p = p.get_nick() or i.replace("_", " ").title()
        else:
            v = self.get_property(p.get_name())
            p = i.replace("_", " ").title()
        self.get_data().update(table=self.__class__.table, column=p, conditions="ID = ?", conds=(self.id,), value=v)

    @staticmethod
    def get_data(): return App.default.data

    @classmethod
    def restore(cls, new=False):
        d = cls.get_data().read(table=cls.table, return_dict=True, force_tuple=True)
        if not d:
            if new: cls()
            return
        for i in d: cls(i)

    @classmethod
    def get_data_properties(cls):
        l = [i for i in (cls.properties if hasattr(cls, "properties") else cls.list_properties())]
        l.insert(0, "maximized")
        l.insert(0, "default_height")
        l.insert(0, "default_width")
        l.insert(0, "id")
        return l

class DBUS:
    def __init__(self, interfaces=None, name="", path="", callback=None, connection=None, bus_type=None, register=True, owner_flag=Gio.BusNameOwnerFlags.REPLACE):
        super().__init__()
        self.connection, self.bus_type, self.interfaces, self.name, self.path, self.callback = connection, bus_type, interfaces or {}, name, path, callback
        self.owner_flag = owner_flag
        self.xml = "<!DOCTYPE node PUBLIC '-//freedesktop//DTD D-BUS Object Introspection 1.0//EN' 'http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd'><node>"
        for i, vv in self.interfaces.items():
            self.xml += f"<interface name='{i}'>"
            if "methods" in vv:
                for n, args in vv["methods"].items():
                    self.xml += f"<method name='{n}'>"
                    for k, v in args.items():
                        self.xml += (f"<arg name='{k}' " if k else "<arg ")
                        for k, v in v.items():
                            self.xml += f"{k}='{v}' "
                        self.xml = self.xml.strip() + "/>"
                    self.xml += "</method>"
            if "properties" in vv:
                for n, args in vv["properties"].items():
                    self.xml += (f"<property name='{n}' " if n else "<property ")
                    for k, v in args.items():
                        self.xml += f"{k}='{v}' "
                    self.xml = self.xml.strip() + "/>"
            if "signals" in vv:
                for n, args in vv["signals"].items():
                    self.xml += f"<signal name='{n}'>"
                    for k, v in args.items():
                        self.xml += f"<arg name='{k}' type='{v}'/>"
                    self.xml += "</signal>"
            self.xml += "</interface>"
        self.xml += "</node>"
        if register: self.register()

    def register(self):
        self.unregister()
        if not self.connection:
            if self.bus_type:
                self.connection = Gio.bus_get_sync(self.bus_type)
            else:
                self.connection = App.default.get_dbus_connection()
                if self.connection: Gio.bus_own_name_on_connection(self.connection, self.name, self.owner_flag)
        if self.connection:
            self.node_info = Gio.DBusNodeInfo.new_for_xml(self.xml)
            for i in self.node_info.interfaces: self.registration_ids.append(self.connection.register_object_with_closures2(self.path, i, self.do_call))
        else: print(self.name, "no BUS")

    def unregister(self):
        if self.connection:
            for i in getattr(self, "registration_ids", []): self.connection.unregister_object(i)
        self.registration_ids = []

    def do_call(self, *args):
        if self.callback: return self.callback(self, *args)

    @staticmethod
    def path(i): return "/" + i.replace(".", "/")

class AutocompleteItem(ListItem):
    def __init__(self): super().__init__(child=Title(ellipsize=True))

    def bind(self):
        self.bindings = [self.item.bind_property("string", self.get_child(), "label", DEFAULT_BIND)]

class Autocomplete(Object, Gtk.Popover):
    listview = GObject.Property(type=Gtk.ListView)
    model = GObject.Property(type=List)
    complete = GObject.Property(type=object)
    row_activate_function = GObject.Property(type=object)
    select_function = GObject.Property(type=object)
    text_activate_function = GObject.Property(type=object)

    def __init__(self, text, select=None, text_activate=None, row_activate=None, complete=None, model=None, factory=None, hexpand=True, max_content_width=-1, max_content_height=400):
        super().__init__(child=ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.EXTERNAL, hscrollbar_policy=Gtk.PolicyType.EXTERNAL, max_content_width=max_content_width, max_content_height=max_content_height, hexpand=hexpand), can_focus=False, has_arrow=False, autohide=False, hexpand=hexpand)
        self.select_function = self.__class__.default_select if select == True else select
        self.text_activate_function= text_activate
        self.row_activate_function = row_activate or self.__class__.default_row_activate
        self.set_css_classes([])
        self.add_css_class("autocomplete")
        self.model = List(Gtk.StringObject) if model == None else model
        self.complete = complete
        text.connect("changed", self.__class__.text_changed)
        self.listview = Gtk.ListView(model=Gtk.SingleSelection(autoselect=False, can_unselect=True), hexpand=hexpand, single_click_activate=True)
        self.listview.get_model().connect("notify::selected", self.__class__.selected_changed, self)
        self.listview.set_css_classes(["navigation-sidebar"])
        self.listview.get_model().connect("notify::n-items", self.__class__.n_items_changed, self)
        self.bind_property("model", self.listview.get_model(), "model", DEFAULT_BIND)
        self.listview.connect("activate", self.__class__.row_activate)
        self.get_child().set_child(self.listview)
        e = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        e.connect("key-pressed", self.__class__.on_key_pressed)
        text.add_controller(e)
        self.set_parent(text)
        self.listview.set_factory(factory or AutocompleteItem.factory)

    def set_text(self, t="", p=-1):
        self.changing = True
        self.get_parent().set_text(t)
        self.get_parent().set_position(p)
        self.changing = False

    @staticmethod
    def selected_changed(l, p, self):
        item = self.listview.get_model().get_selected_item()
        if item and self.select_function: self.select_function(self.get_parent(), self, item)

    @staticmethod
    def default_select(text, self, item):
        t = item.get_string()
        self.set_text(t)

    @staticmethod
    def default_row_activate(text, self, item):
        t = item.get_string() if item else ""
        if not item or text.get_text() == t:
            self.popdown()
            self.model.replace()
            return True
        self.set_text(t)
        return True

    @staticmethod
    def on_key_pressed(e, k, kc, s):
        text = e.get_widget()
        if not text.get_mapped(): return
        self = next((i for i in text if isinstance(i, Autocomplete)), False)
        if not self: return
        if k == Gdk.KEY_Return:
            if s == 0 and self.get_mapped():
                self.row_activate(self.listview, self.listview.get_model().get_selected())
                return True
            elif self.text_activate_function: return self.text_activate_function(text, self, s)
        if self.get_mapped() and k in (Gdk.KEY_Down, Gdk.KEY_Up):
            n = self.listview.get_model().get_selected()
            if k == Gdk.KEY_Up:
                if n == 0:
                    n = self.listview.get_model().get_n_items() - 1
                    if n == 0:
                        n = None
                else:
                    if self.listview.get_model().get_n_items():
                        n -= 1
                    else:
                        n = None
            else:
                n += 1
                if not self.listview.get_model().get_n_items():
                    n = None
                elif n >= self.listview.get_model().get_n_items():
                    n = 0
            if n != None: self.listview.scroll_to(n, Gtk.ListScrollFlags.SELECT)
            return True
        if k == Gdk.KEY_Escape and self.get_mapped():
            self.model.replace()
            self.popdown()
            return True

    @staticmethod
    def n_items_changed(a, b, self):
        self.popdown()
        if a.get_n_items() != 0: Task.invoke(self.popup)

    @staticmethod
    def text_changed(t):
        if not t.get_mapped(): return
        if getattr(t, "changing", False): return
        self = next((i for i in t if isinstance(i, Autocomplete)), False)
        if not self or getattr(self, "changing", False): return
        if self.complete:
            self.model.replace()
            self.complete(self, self.get_parent())

    @staticmethod
    def row_activate(l, n):
        if not isinstance(n, int): return
        self = l.get_ancestor(Autocomplete)
        if not self: return
        if self.row_activate_function: self.row_activate_function(self.get_parent(), self, l.get_model().get_item(n))

class PopupDialogButton(Gtk.Button):
    def __init__(self):
        super().__init__()
        self.connect("notify::root", self.__class__.root_changed)
        self.connect("clicked", self.__class__.do)

    @staticmethod
    def do(self):
        self = PopupDialog.get_self(self)
        if not self: return
        if self.window and self.window.get_mapped(): self.present()
        else: self.popout()

    @staticmethod
    def root_changed(self, p):
        if isinstance(PopupDialog.get_root(self), Dialog): self.set_properties(icon_name="external-link-symbolic", tooltip_text="Pop Out")
        else: self.set_properties(icon_name="edit-undo-symbolic", tooltip_text="Back")

class PopupDialog(Object, GObject.Object):
    title = GObject.Property(type=str)

    @GObject.Property(type=Gtk.Widget)
    def window(self): return getattr(self, "_window", None)

    @window.setter
    def window(self, window):
        self._window = window
        if self.window and not getattr(self.window, "popup_dialog", None):
            self.window.connect("close-request", self.__class__.do_close)
            self.bind_property("title", self.window, "title", DEFAULT_BIND)
            self.window.popup_dialog = self
            for i in self.css_classes: self.window.add_css_class(i)
            Window.controller_init(self, self.window)

    @GObject.Property(type=Gtk.Widget)
    def dialog(self): return getattr(self, "_dialog", None)

    @dialog.setter
    def dialog(self, dialog):
        self._dialog = dialog
        if self.dialog and not getattr(self.dialog, "popup_dialog", None):
            self.dialog.connect("closed", self.__class__.do_close)
            self.bind_property("title", self.dialog, "title", DEFAULT_BIND)
            self.dialog.popup_dialog = self
            for i in self.css_classes: self.dialog.add_css_class(i)
            Window.controller_init(self, self.dialog)

    css_classes = GObject.Property(type=GObject.Strv)

    @GObject.Property(type=Gtk.Widget)
    def content(self): return getattr(self, "_content", None)

    @content.setter
    def content(self, v):
        self._content = v
        if self.dialog and self.dialog.get_mapped(): self.present()
        elif self.window and self.window.get_mapped(): self.popout()
        else: self.reset_content()

    def get_root(w):
        if isinstance(w, PopupDialog): return (w.window.get_root() if w.window and w.window.get_mapped() else w.dialog.get_root() if w.dialog and w.dialog.get_mapped() else None)
        dialog = w if isinstance(w, Dialog) else w.get_ancestor(Dialog)
        return dialog if dialog else Gtk.Window.get_root(w)

    @staticmethod
    def get_self(w):
        self = getattr(PopupDialog.get_root(w), "popup_dialog", None)
        return self if self else None

    window_kwargs = GObject.Property(type=object)
    dialog_kwargs = GObject.Property(type=object)

    def __init__(self, title="", content=None, window=None, dialog=None, window_kwargs=None, dialog_kwargs=None, css_classes=None, **kwargs):
        dialog_kwargs = dialog_kwargs or {}
        window_kwargs = window_kwargs or {}
        window_kwargs["application"] = None
        for i in ("width", "height"):
            if f"content_{i}" in kwargs:
                dialog_kwargs.setdefault(f"content_{i}", kwargs.get(f"content_{i}", 360))
                if not f"default_{i}" in kwargs: window_kwargs.setdefault(f"default_{i}", kwargs.get(f"content_{i}", 360))
            if f"default_{i}" in kwargs:
                window_kwargs.setdefault(f"default_{i}", kwargs.get(f"default_{i}", 360))
                if not f"content_{i}" in kwargs: dialog_kwargs.setdefault(f"content_{i}", kwargs.get(f"default_{i}", 360))
            if f"content_{i}" in kwargs: del kwargs[f"content_{i}"]
            if f"default_{i}" in kwargs: del kwargs[f"default_{i}"]
        super().__init__(window_kwargs=window_kwargs, dialog_kwargs=dialog_kwargs, css_classes=css_classes or [], title=title, window=window, dialog=dialog, content=content, **kwargs)

    def get_mapped(self): return (self.dialog and self.dialog.get_mapped()) or (self.window and self.window.get_mapped())

    def get_child(self):
        if self.content: return self.content.get_parent()

    def remove_css_class(self, i):
        self.css_classes = [it for it in self.css_classes if not it == i]
        if self.dialog: self.dialog.remove_css_class(i)
        if self.window: self.window.remove_css_class(i)

    def add_css_class(self, i):
        self.css_classes = list(set([it for it in self.css_classes] + [i]))
        if self.dialog: self.dialog.add_css_class(i)
        if self.window: self.window.add_css_class(i)

    @staticmethod
    def do_close(w):
        self = PopupDialog.get_self(w)
        if not self: return
        if not getattr(self, "doing", False):
            if getattr(self, "do_closed", False): self.do_closed(self)
            self.do_dispose()

    def pick(self, *args):
        if self.window and self.window.get_mapped(): return self.window.pick(*args)
        if self.dialog and self.dialog.get_mapped(): return self.dialog.pick(*args)

    def do_dispose(self):
        self.doing = True
        self.reset_content()
        w, d = self.window, self.dialog
        self.window = self.dialog = None
        if d:
            d.close()
            d.popup_dialog = None
        if w:
            w.set_application(None)
            if w.get_surface():
                w.close()
                w.destroy()
            w.popup_dialog = None
        self.do_closed = self.doing = False

    def reset_content(self):
        if self.window: self.window.set_content(None)
        if self.dialog: self.dialog.set_content(None)
        if self.content and self.content.get_parent(): self.content.unparent()

    def close(self):
        self.doing = True
        for i in (self.window, self.dialog):
            if i and (i.get_mapped() or i.get_visible()): i.close()
        self.doing = False
        self.__class__.do_close(self)

    def present(self, a=None):
        self.doing = True
        if self.window: self.window.set_visible(False)
        self.reset_content()
        if self.content:
            if not self.dialog:
                self.dialog = Dialog(**self.dialog_kwargs)
            self.dialog.set_content(self.content)
            root = a if a and a != self.window else Window.get_presentable()
            self.dialog.present(root)
            if root: root.present()
        self.doing = False

    def popout(self):
        self.doing = True
        self.reset_content()
        if self.dialog: self.dialog.close()
        if self.content:
            if not self.window:
                self.window = Window(**self.window_kwargs)
            if not self.window.get_content() == self.content: self.window.set_content(self.content)
            self.window.present()
        self.doing = False

    @staticmethod
    def get_all():
        l = set()
        for i in Dialog.get_all() + Gtk.Window.list_toplevels():
            s = getattr(i, "popup_dialog", False)
            if s: l.add(s)
        return list(l)

class Shortcut(ListObject):
    name = GObject.Property(type=str)
    value = GObject.Property(type=str)

class ShortcutsGroup(List):
    name = GObject.Property(type=str)
    def __init__(self, **kwargs): super().__init__(Shortcut, **kwargs)

class ShortcutsDialog(PopupDialog):
    groups = GObject.Property(type=Gtk.FlattenListModel)
    search = GObject.Property(type=str)
    def __init__(self, shortcuts, **kwargs):
        self.groups_page = GroupsPage()
        overlay = Gtk.Overlay(child=ScrolledWindow(child=self.groups_page))
        self.status = StatusPage(visible=False)
        overlay.add_overlay(self.status)
        toolbar = ToolbarView(content=overlay)
        search = Gtk.SearchEntry(placeholder_text="Search Shortcuts")
        header = HeaderBar(title_widget=search)
        header.pack_end(PopupDialogButton())
        toolbar.add_top_bar(header)
        super().__init__(groups=Gtk.FlattenListModel.new(List(Gio.ListModel)), default_width=600, default_height=800, content=toolbar, **kwargs)
        self.connect("notify::search", self.__class__.do_search)
        self.add_css_class("shortcuts")
        self.filter = WrapBox(align=0.5, child_spacing=6, line_spacing=6, css_classes=["navigation-box"])
        self.groups_page.add(self.filter)
        self.bind_property("search", search, "text", SYNC_BIND)
        shortcuts = shortcuts or {}
        for name, values in shortcuts.items(): self.append(ShortcutsGroup(name=name, list=[{"name": k, "value": v} for k, v in values.items()]))
        self.groups.connect("items-changed", self.__class__.do, self)
        if shortcuts: self.do()
        else: self.do_search()

    def append(self, group): self.groups.get_model().append(group)

    def get_sections(self): return [i for i in self.groups.get_model()]

    def do_search(self, *_):
        t = self.search.lower()
        self.status.set_properties(title="No Results" if t else "Empty", icon_name="edit-find-symbolic" if t else "keyboard-symbolic")
        vv = False
        self.filtering = True
        for group in self.groups_page:
            if group == self.filter:
                for i in group: i.set_active(False)
                v = self.groups.get_n_items() and not t
            else:
                v = False
                for row in group:
                    row.set_visible(not t or t in row.shortcut.lower() or t in row.title.lower())
                    v = v or row.get_visible()
            group.set_visible(v)
            vv = vv or group.get_visible()
        self.status.set_visible(not self.groups.get_n_items() or not vv)
        self.filtering = False

    def toggle_filter(b, *_):
        self = PopupDialog.get_self(b)
        if getattr(self, "filtering", False): return
        self.filtering = True
        for group in self.groups_page:
            if group == self.filter:
                for i in group:
                    if i == b: continue
                    i.set_active(False)
            else: group.set_visible(not b.get_active() or group.title == b.get_label())
        self.filtering = False

    def do(*args):
        self = next((i for i in args if isinstance(i, ShortcutsDialog)), None)
        if not self: return
        self.filter.remove_all()
        self.filter.set_visible(len(self.get_sections()) > 3)
        if self.filter.get_visible():
            for i in self.get_sections(): self.filter.append(Button(bindings=[(i, "name", None, "label")], t=Gtk.ToggleButton, callback=self.__class__.toggle_filter))
        for i in [i for i in self.groups_page]:
            if not i == self.filter: self.groups_page.remove(i)
        for group in self.get_sections():
            g = RowsGroup()
            group.bind_property("name", g, "title", DEFAULT_BIND)
            for i in group:
                row = ShortcutRow()
                i.bind_property("name", row, "title", DEFAULT_BIND)
                i.bind_property("value", row, "shortcut", DEFAULT_BIND, self.__class__.value_bind)
                g.add(row)
            self.groups_page.add(g)

    @staticmethod
    def value_bind(b, v): return " ".join(App.default.get_accels_for_action(v)) if v and v.startswith(("win.", "app.")) else v

class AboutDialog(PopupDialog):
    application_name = GObject.Property(type=str)
    issue_url = GObject.Property(type=str)
    website = GObject.Property(type=str)
    application_icon = GObject.Property(type=str)
    license_type = GObject.Property(type=Gtk.License, default=Gtk.License.UNKNOWN)
    developer_name = GObject.Property(type=str)
    version = GObject.Property(type=str)
    release_notes = GObject.Property(type=str)

    def __init__(self, **kwargs):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START)
        view = NavigationView()
        toolbar = ToolbarView(content=ScrolledWindow(css_classes=["main-page"], child=box))
        super().__init__(content_height=570, content_width=360, content=view, window_kwargs={"hide_on_close": True}, **kwargs)
        view.add(child=toolbar, title="About")
        self.add_css_class("about")
        header = HeaderBar(title_widget=Bin())
        header.pack_end(PopupDialogButton())
        toolbar.add_top_bar(header)
        s = StatusPage()
        s.get_first_child().set_properties(pixel_size=128, css_classes=["icon-dropshadow"])
        self.bind_property("application-icon", s, "icon-name", DEFAULT_BIND)
        self.bind_property("application-name", s, "title", DEFAULT_BIND)
        self.bind_property("developer-name", s, "description", DEFAULT_BIND)
        box.append(s)
        box.append(Button(bindings=[(self, "version", None, "label"), (None, "label", None, "visible", DEFAULT_BIND, bool_bind)], callback=self.__class__.copy_version, halign=Gtk.Align.CENTER, css_classes=["app-version"]))
        groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["groups"])
        details = RowsGroup()
        details.add(PageRow(title="What's New", name="New"))
        r = LinkRow(title="Website")
        self.bind_property("website", r, "link", DEFAULT_BIND)
        r.bind_property("link", r, "visible", DEFAULT_BIND, bool_bind)
        details.add(r)
        groups.append(details)
        support = RowsGroup()
        r = LinkRow(title="Report an Issue")
        self.bind_property("issue-url", r, "link", DEFAULT_BIND)
        r.bind_property("link", r, "visible", DEFAULT_BIND, bool_bind)
        support.add(r)
        groups.append(support)
        credits = RowsGroup()
        credits.add(PageRow(title="Legal"))
        groups.append(credits)
        box.append(groups)
        toolbar = ToolbarView(content=StatusPage(icon_name="info-outline-symbolic", title="Empty"))
        header = HeaderBar()
        toolbar.add_top_bar(header)
        view.add(child=toolbar, title="What's New", name="New")
        l = Title(selectable=True, halign=Gtk.Align.FILL)
        self.bind_property("license-type", l, "label", DEFAULT_BIND, self.__class__.license_bind)
        l.bind_property("label", l, "visible", DEFAULT_BIND, bool_bind)
        toolbar = ToolbarView(content=l)
        header = HeaderBar()
        toolbar.add_top_bar(header)
        view.add(child=toolbar, title="Legal", name="Legal")

    @staticmethod
    def license_bind(b, v): return Gtk.License(v).name.replace("_", " ")

    @staticmethod
    def copy_version(b):
        Gdk.Display.get_default().get_clipboard().set(b.get_label())
        Toast("Copied to clipboard")

class BarChartBar(ListObject):
    title = GObject.Property(type=str)
    value = GObject.Property(type=int)

    @GObject.Property(type=int, flags=GObject.ParamFlags.READABLE)
    def height(self):
        f = max(self.max_height, 1) / (self.max_value or 1)
        return self.value * f

    max_value = GObject.Property(type=int)
    max_height = GObject.Property(type=int)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        for i in ("value", "max-value", "max-height"): self.connect(f"notify::{i}", self.__class__.update_height)

    def update_height(self, *_):
        if self.value > self.max_value:
            self.max_value = self.value
            return
        self.notify("height")

class BarChartBarItem(ListItem):
    def __init__(self):
        super().__init__(css_name="bar", valign=Gtk.Align.END)

    def bind(self):
        self.bindings.append(self.item.bind_property("title", self, "tooltip-text", DEFAULT_BIND))
        self.bindings.append(self.item.bind_property("height", self, "height-request", DEFAULT_BIND))

class BarChart(Object, Gtk.ListView):
    bars = GObject.Property(type=List, flags=GObject.ParamFlags.READWRITE | GObject.ParamFlags.CONSTRUCT_ONLY)
    max_value = GObject.Property(type=int)

    def __init__(self, data=None, height_request=300):
        super().__init__(css_name="bar-chart", orientation=Gtk.Orientation.HORIZONTAL, model=Gtk.NoSelection(), factory=BarChartBarItem.factory, height_request=height_request, bars=List(BarChartBar), halign=Gtk.Align.CENTER)
        self.set_css_classes([])
        self.bind_property("bars", self.get_model(), "model", DEFAULT_BIND)
        self.bars.connect("items-changed", self.__class__.items_changed, self)
        self.bars.replace(data)

    @staticmethod
    def items_changed(l, p, r, a, self):
        self.max_value = max((i.value for i in self.bars), default=1) or 1
        for i in self.bars:
            for it in getattr(i, "bindings", []): it.unbind()
            i.bindings = [self.bind_property("max-value", i, "max-value", SYNC_BIND), self.bind_property("height-request", i, "max-height", SYNC_BIND)]

class CalendarHeatmapDay(ListObject):
    type = GObject.Property(type=str)
    title = GObject.Property(type=str)
    value = GObject.Property(type=int)

    @GObject.Property(type=float, flags=GObject.ParamFlags.READABLE)
    def opacity(self): return 0 if self.type == "Pad" else 1 if self.value == 0 else max(0.15, float(self.value / (self.max_value or 1)))

    max_value = GObject.Property(type=int)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        for i in ("value", "max-value"): self.connect(f"notify::{i}", self.__class__.update_opacity)

    def update_opacity(self, *_):
        if self.value > self.max_value:
            self.max_value = self.value
            return
        self.notify("opacity")

class CalendarHeatmapDayItem(ListItem):
    def bind(self):
        self.bindings.append(self.item.bind_property("title", self, "tooltip-text", DEFAULT_BIND))
        self.bindings.append(self.item.bind_property("opacity", self, "opacity", DEFAULT_BIND))
        self.bindings.append(self.item.bind_property("opacity",self, "css-classes", DEFAULT_BIND, CalendarHeatmapDayItem.css_bind))

    @staticmethod
    def css_bind(b, v):
        self = b.get_property("source")
        l = []
        if self.type: l.append(self.type.lower())
        if self.value == 0 and not self.type == "Pad": l.append("empty")
        return l

class CalendarHeatmap(Object, Gtk.GridView):
    days = GObject.Property(type=List, flags=GObject.ParamFlags.READWRITE | GObject.ParamFlags.CONSTRUCT_ONLY)
    max_value = GObject.Property(type=int)
    year = GObject.Property(type=int, default=1, minimum=1)

    def __init__(self, data=None, year=1, title=False):
        super().__init__(halign=Gtk.Align.CENTER, min_columns=53, max_columns=53, model=Gtk.NoSelection(), factory=CalendarHeatmapDayItem.factory, css_name="calendar-heatmap", days=List(CalendarHeatmapDay))
        self.set_css_classes([])
        self.year = year
        self.connect("notify::year", self.__class__.do)
        self.days.connect("items-changed", self.__class__.items_changed, self)
        self.days.replace(data)

    @staticmethod
    def items_changed(l, p, r, a, self): self.do()

    def do(self, *_):
        m = List(CalendarHeatmapDay)
        start = GLib.DateTime.new_local(self.year, 1, 1, 0, 0, 0)
        end = GLib.DateTime.new_local(self.year, 12, 31, 0, 0, 0)
        first_weekday = start.get_day_of_week() % 7
        days_in_year = end.get_day_of_year()
        self.max_value = max((i.value for i in self.days), default=1)
        for i in self.days:
            i.type = "Day"
            for it in getattr(i, "bindings", []): it.unbind()
            i.bindings = [self.bind_property("max-value", i, "max-value", SYNC_BIND)]
        for weekday in range(7):
            for week in range(53):
                day_index = week * 7 + weekday - first_weekday
                if 0 <= day_index < days_in_year:
                    if len(self.days) > day_index:
                        cell = self.days[day_index]
                    else:
                        cell = CalendarHeatmapDay(type="Day")
                else:
                    cell = CalendarHeatmapDay(type="Pad")
                m.append(cell)
        self.get_model().set_model(m)

class RGBA(Gdk.RGBA):
    def __init__(self, s="#ffffff", validate=False):
        super().__init__()
        if isinstance(s, str):
            if s.startswith("rgb(") and s.endswith(")") and len(s.split(",")) == 3:
                r = [i.strip() for i in s.strip("rgb() ").split(",")]
                if all("." in i for i in r):
                    r = [str(float(i) * 255) for i in r]
                    s = f"rgb({', '.join(r)})"
        elif s:
            s = "rgba(" + ", ".join(tuple(str(i) for i in RGBA.rgb(s, a=True))) + ")"
        r = self.parse(s or "#ffffff")
        if validate:
            self.valid = r

    def rgb(c, f=False, a=False):
        nu = 4 if a else 3
        if isinstance(c, Gdk.RGBA):
            c = c.to_string()
        if isinstance(c, str):
            c = [float(i.strip()) if "." in i.strip() else int(i.strip()) for i in c.split("(", 1)[-1].rsplit(")", 1)[0].split(",")]
        if not isinstance(c, list):
            c = list(i for i in c)
        if len(c) > nu:
            c = c[:nu]
        n = [i / 255 for i in c] if f and any(i > 1 for i in c) else [i * 255 if type(i) == float and 1 >= i else i for i in c]
        while not len(n) == nu: n.append(1)
        return tuple(i for i in n)

class DonutChart(Object, Gtk.DrawingArea):
    segments = GObject.Property(type=object)
    tooltips = GObject.Property(type=object)
    colors = GObject.Property(type=object)
    hovered = GObject.Property(type=str)
    animation = GObject.Property(type=TimedAnimation)
    default_colors = [RGBA(i) for i in ("#99c1f1", "#62a0ea", "#3584e4", "#1c71d8", "#1a5fb4")]
    def __init__(self, segments=None, **kwargs):
        if not segments:
            segments = {}
        super().__init__(css_name="donut-chart", has_tooltip=True, **kwargs)
        self.segments = segments
        self.animation = TimedAnimation(widget=self, value_from=0.0, value_to=1.0, duration=200, target=self.set_animation_progress)
        self.set_draw_func(self.__class__.do_draw_func)
        Window.controller_init(self)
        for i in ("segments", "colors", "tooltips"): self.connect(f"notify::{i}", queue_draw)

    @staticmethod
    def do_draw_func(self, cr, width, height):
        if not self.segments: return
        if self.segments and sum(self.segments.values()) != 100:
            print("DonutChart:", "segments don't add to 100")
            return
        if self.colors and len(self.segments) > len(self.colors):
            print("DonutChart:", "not enough colors")
            return
        if self.tooltips and len(self.segments) > len(self.tooltips):
            print("DonutChart:", "not enough tooltips")
            return
        total = sum(self.segments.values())
        if total <= 0: return
        from math import radians, pi, tau, cos, sin
        cx = width / 2
        cy = height / 2
        radius = min(width, height) * 0.32
        line_width = min(width, height) * 0.16
        gap = radians(0)
        start_angle = -pi / 2
        for i, segment in enumerate(self.segments.keys()):
            fraction = self.segments[segment] / total
            full_angle = fraction * tau
            hover = 0.0 if not getattr(self, "hover_values", False) else self.hover_values[i]
            angle_start = start_angle + gap / 2
            angle_end = start_angle + full_angle - gap / 2
            mid_angle = start_angle + full_angle / 2
            offset = 10 * hover
            r = radius + 8 * hover
            cr.save()
            cr.translate(cos(mid_angle) * offset, sin(mid_angle) * offset)
            color = self.get_color(i)
            cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
            cr.set_line_width(line_width)
            cr.set_line_cap(0)
            if angle_end > angle_start:
                cr.arc(cx, cy, r, angle_start, angle_end)
                cr.stroke()
            cr.restore()
            start_angle += full_angle

    def get_color(self, i=0):
        if self.colors and len(self.colors) > i:
            color = self.colors[i]
        else:
            color = DonutChart.default_colors[i] if len(DonutChart.default_colors) > i else DonutChart.default_colors[0]
        return color

    def get_tooltip(self, segment=""):
        if not segment: return ""
        t = ""
        if self.tooltips:
            n = list(self.segments.keys()).index(segment)
            if len(self.tooltips) > n:
                t = self.tooltips[n]
        if t == "":
            t = f"{segment} - {self.segments[segment]}%"
        return t

    def get_segment(self, x, y):
        if not self.segments: return
        total = sum(self.segments.values())
        if not total: return
        from math import atan2, sqrt, pi, tau
        w, h = self.get_width(), self.get_height()
        cx, cy = w / 2, h / 2
        radius, width = min(w, h) * .32, min(w, h) * .16
        dx, dy = x - cx, y - cy
        if not radius - width / 2 <= sqrt(dx * dx + dy * dy) <= radius + width / 2 + 15: return
        angle = (atan2(dy, dx) + pi / 2) % tau
        current = 0
        for i, segment in enumerate(self.segments.keys()):
            sweep = self.segments[segment] / total * tau
            if current <= angle < current + sweep: return segment
            current += sweep

    @staticmethod
    def do_query_tooltip(self, x, y, keyboard_mode, tooltip):
        segment = self.get_segment(x, y)
        if not segment: return False
        tooltip.set_text(self.get_tooltip(segment))
        return True

    @staticmethod
    def on_event_motion(e, x, y):
        self = e.get_widget()
        segment = self.get_segment(x, y)
        if segment == self.hovered: return
        self.hovered = segment
        self.animation.play()
        self.set_has_tooltip(False)
        GLib.timeout_add(50, self.set_has_tooltip, True)

    @staticmethod
    def on_event_leave(e):
        self = e.get_widget()
        if not self.hovered: return
        self.hovered = ""
        self.animation.play()

    def set_animation_progress(self, progress):
        self.hover_values = [start + (end - start) * progress for start, end in zip(getattr(self, "hover_values", [0.0] * len(self.segments)), [1.0 if i == self.hovered else 0.0 for i in self.segments])]
        self.queue_draw()

class DonutChartLegend(Object, Gtk.Box):
    segments = GObject.Property(type=object)
    tooltips = GObject.Property(type=object)
    colors = GObject.Property(type=object)
    def __init__(self, donut=None, **kwargs):
        super().__init__(css_name="donut-chart-legend", orientation=Gtk.Orientation.VERTICAL, **kwargs)
        for i in ("segments", "colors", "tooltips"): self.connect(f"notify::{i}", self.__class__.do)
        if donut:
            for i in ("tooltips", "colors", "segments"): donut.bind_property(i, self, i, DEFAULT_BIND)

    @staticmethod
    def do(self, p=None):
        while self.get_first_child(): self.get_first_child().unparent()
        if not self.segments: return
        if self.segments and sum(self.segments.values()) != 100: return
        for n, i in enumerate(self.segments.keys()):
            b = Gtk.Box(css_name="item")
            d = Gtk.DrawingArea(overflow=Gtk.Overflow.HIDDEN, css_name="color")
            d.color = DonutChart.get_color(self, n)
            d.set_draw_func(self.__class__.do_draw_func)
            b.append(d)
            b.append(Title(ellipsize=True, label=DonutChart.get_tooltip(self, i)))
            self.append(b)

    @staticmethod
    def do_draw_func(self, cr, width, height):
        color = self.color
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.paint()

class TimedButton(Object, Gtk.Button):
    seconds = GObject.Property(type=int, default=5, minimum=1)
    def __init__(self, callback=False, **kwargs):
        super().__init__(child=Gtk.DrawingArea(), css_classes=["flat", "circular", "timed"], **kwargs)
        if callback:
            self.do_reached = callback
        self.get_child().set_draw_func(self.__class__.do_draw_func)
        for i in ("sensitive", "visible"): self.connect(f"notify::{i}", self.__class__.changed)

    @staticmethod
    def changed(self, p):
        if self.should(): self.start()
        else: self.stop()

    @staticmethod
    def do_map(self):
        Gtk.Button.do_map(self)
        if self.should(): self.start()

    @staticmethod
    def do_unmap(self):
        Gtk.Button.do_unmap(self)
        self.stop()

    def start(self):
        self.stop()
        self.do_clicked()
        self.source = GLib.timeout_add(16, self.tick)

    def stop(self):
        s = getattr(self, "source", False)
        if s != False:
            try:
                GLib.source_remove(s)
                del self.source
            except: return

    def do_clicked(self, *_):
        if not self.should(): return
        self._start = GLib.get_monotonic_time()
        self.get_child().queue_draw()

    def get_elapsed(self): return(GLib.get_monotonic_time() - self._start) / 1000000.0

    def should(self): return self and self.get_mapped() and self.get_visible() and self.get_sensitive()

    def tick(self):
        if not self.should():
            self.get_child().queue_draw()
            return False
        elapsed = self.get_elapsed()
        if elapsed >= self.seconds:
            if hasattr(self, "do_reached"): self.do_reached(self)
            self._start = GLib.get_monotonic_time()
        self.get_child().queue_draw()
        return True

    def do_draw_func(area, cr, width, height):
        self = area.get_parent()
        if not self or not self.should(): return
        cx = width / 2.0
        cy = height / 2.0
        radius = min(cx, cy)
        elapsed = self.get_elapsed()
        progress = min(max(elapsed / self.seconds, 0.0), 1.0)
        from math import pi
        start = -0.5 * pi + progress * 2.0 * pi
        cr.move_to(cx, cy)
        cr.arc(cx, cy, radius, start, -0.5 * pi + 2.0 * pi)
        cr.close_path()
        color = area.get_style_context().get_color()
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        cr.fill()

class ScrolledWindow(Object, Gtk.ScrolledWindow):
    shortcuts = {"Move Up": "w Up", "Move Down": "s Down", "Move Left": "a Left", "Move Right": "d Right"}
    moves = {Gdk.KEY_a: (True, -1), Gdk.KEY_Left: (True, -1), Gdk.KEY_d: (True, 1), Gdk.KEY_Right: (True, 1), Gdk.KEY_w: (False, -1), Gdk.KEY_Up: (False, -1), Gdk.KEY_s: (False, 1), Gdk.KEY_Down: (False, 1), Gdk.KEY_Page_Up: (False, -1), Gdk.KEY_Page_Down: (False, 1), Gdk.KEY_Home: (False, -1), Gdk.KEY_End: (False, 1)}

    def __init__(self, **kwargs):
        kwargs.setdefault("focusable", True)
        kwargs.setdefault("propagate_natural_height", True)
        kwargs.setdefault("propagate_natural_width", True)
        super().__init__(**kwargs)
        self.animations, self.pointer = {}, (0, 0)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self.__class__.on_scroll)
        motion = Gtk.EventControllerMotion(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for i in ("enter", "motion"): motion.connect(i, self.__class__.on_motion)
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self.__class__.on_key_pressed)
        for i in (scroll, motion, key): self.add_controller(i)

    def scroll_by(self, adjustment, delta):
        animation = self.animations.get(adjustment)
        if not animation: animation = self.animations[adjustment] = TimedAnimation(widget=self, duration=200, target=adjustment.set_value)
        start = animation.value_to if animation._running else adjustment.get_value()
        end = max(adjustment.get_lower(), min(start + delta, adjustment.get_upper() - adjustment.get_page_size()))
        if end == start: return False
        animation.set_properties(value_from=adjustment.get_value(), value_to=end)
        animation.play()
        return True

    @staticmethod
    def on_motion(e, x, y): e.get_widget().pointer = (x, y)

    @staticmethod
    def on_scroll(e, x, y):
        self, state = e.get_widget(), e.get_current_event_state()
        w = self.pick(*self.pointer, Gtk.PickFlags.DEFAULT)
        if e.get_unit() != Gdk.ScrollUnit.WHEEL or not w or w.get_ancestor(ScrolledWindow) != self: return False
        if Gdk.ModifierType.SHIFT_MASK in state: x, y = y, x
        return any([self.scroll_by(a, d * a.get_page_size() ** (2 / 3)) for a, d in ((self.get_hadjustment(), x), (self.get_vadjustment(), y)) if d])

    @staticmethod
    def on_key_pressed(e, v, kc, s):
        self, v = e.get_widget() if isinstance(e.get_widget(), ScrolledWindow) else e.get_widget().get_ancestor(ScrolledWindow), Gdk.keyval_to_lower(v)
        if v not in self.moves or s & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK): return False
        horizontal, sign = self.moves[v]
        a = self.get_hadjustment() if horizontal else self.get_vadjustment()
        amount = a.get_upper() if v in (Gdk.KEY_Home, Gdk.KEY_End) else a.get_page_increment() if v in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down) or Gdk.ModifierType.SHIFT_MASK in s else a.get_step_increment()
        return self.scroll_by(a, sign * amount)

class Masonry(Object, Gtk.Widget):
    max_columns = GObject.Property(type=int, default=4, minimum=1)
    spacing = GObject.Property(type=int, default=10, minimum=0)

    def __init__(self, children=None, **kwargs):
        kwargs.setdefault("css_name", "masonry")
        super().__init__(**kwargs)
        self.children = []
        for i in ("max-columns", "spacing"): self.connect(f"notify::{i}", queue_resize)
        for i in children or []: self.append(i)

    def __iter__(self):
        for i in self.children: yield i

    def insert(self, child, position):
        if child in self.children: return
        if child.get_parent(): child.unparent()
        self.children.insert(position, child)
        child.set_parent(self)

    def append(self, child): self.insert(child, len(self.children))
    def prepend(self, child): self.insert(child, 0)
    def add(self, child): self.append(child)

    def remove(self, child):
        if child not in self.children: return child.unparent()
        self.children.remove(child)
        child.unparent()

    def remove_all(self):
        for i in self.children[:]: self.remove(i)

    def get_first_child(self): return self.children[0] if self.children else None
    def get_last_child(self): return self.children[-1] if self.children else None

    def arrange(self, width):
        n = min(self.max_columns, max(2, (width - 1) // 600 + 2))
        column = max(1, (width - self.spacing * (n - 1)) // n)
        heights, items = [0] * n, []
        for child in self.children:
            if not child.should_layout(): continue
            w = max(column, child.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
            h = child.measure(Gtk.Orientation.VERTICAL, w)[1]
            i = heights.index(min(heights))
            items.append((child, i, i * (column + self.spacing), heights[i], w, h))
            heights[i] += h + self.spacing
        return items, max(0, max(heights) - self.spacing)

    def do_get_request_mode(self): return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            height = self.arrange(for_size if for_size >= 0 else self.do_measure(Gtk.Orientation.HORIZONTAL, -1)[1])[1]
            return height, height, -1, -1
        sizes = [i.measure(orientation, -1) for i in self.children if i.should_layout()]
        minimum, natural = (n * max((i[index] for i in sizes), default=0) + self.spacing * (n - 1) for index, n in enumerate((min(2, self.max_columns), self.max_columns)))
        return minimum, max(minimum, natural), -1, -1

    def do_size_allocate(self, width, height, baseline):
        for child, _, x, y, w, h in self.arrange(width)[0]: child.allocate(w, h, -1, Gsk.Transform.new().translate(Graphene.Point().init(x, y)))

    def do_dispose(self): self.remove_all()

class RowsGroup(Object, Gtk.Box):
    header_suffix = GObject.Property(type=Gtk.Widget)

    title = GObject.Property(type=str)
    description = GObject.Property(type=str)

    def __iter__(self):
        for i in self.listbox: yield i

    @GObject.Property(type=bool, default=False)
    def separate_rows(self): return getattr(self, "_separate_rows", False)

    @separate_rows.setter
    def separate_rows(self, value):
        setattr(self, "_separate_rows", value)
        if self.separate_rows: self.listbox.set_css_classes(["boxed-list-separate"])
        else: self.listbox.set_css_classes(["boxed-list"])

    def __init__(self, separate_rows=False, header_suffix=None, **kwargs):
        super().__init__(css_name="preferencesgroup", hexpand=True, orientation=Gtk.Orientation.VERTICAL, **kwargs)
        for i in ("title", "description", "header-suffix"): self.connect(f"notify::{i}", self.__class__.sync_header)
        self.header = Gtk.CenterBox(css_classes=["header"], hexpand=True, valign=Gtk.Align.CENTER)
        box = Gtk.Box(valign=Gtk.Align.CENTER, halign=Gtk.Align.START, css_classes=["labels"], orientation=Gtk.Orientation.VERTICAL)
        title = Title(ellipsize=True, css_classes=["heading", "h4"])
        self.bind_property("title", title, "label", DEFAULT_BIND)
        self.bind_property("title", title, "visible", DEFAULT_BIND, bool_bind)
        box.append(title)
        description = Title(css_classes=["body", "dimmed"])
        self.bind_property("description", description, "label", DEFAULT_BIND)
        self.bind_property("description", description, "visible", DEFAULT_BIND, bool_bind)
        box.append(description)
        self.header.set_start_widget(box)
        self.append(self.header)
        self.listbox = Gtk.ListBox(hexpand=True, selection_mode=Gtk.SelectionMode.NONE)
        self.add = self.listbox.append
        self.remove = self.listbox.remove
        self.bind_model = self.listbox.bind_model
        self.get_row = self.listbox.get_row_at_index
        self.append(self.listbox)
        self.separate_rows = separate_rows
        self.bind_property("header-suffix", self.header, "end-widget", DEFAULT_BIND)
        self.header_suffix = header_suffix

    @staticmethod
    def sync_header(self, *_): self.header.set_visible(bool(self.title or self.description or self.header_suffix))

class GroupsPage(ScrolledWindow):
    def __iter__(self):
        for i in self.get_child().get_child(): yield i

    def __init__(self): super().__init__(child=Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["groups"]))

    def add(self, i):
        if isinstance(i, Gtk.ListBoxRow):
            group = self.get_group(-1)
            if not group:
                group = RowsGroup()
                self.add(group)
            group.add(i)
        else: self.get_child().get_child().append(i)

    def get_group(self, n=0):
        groups = [i for i in self]
        return groups[n] if groups and len(groups) > n else None

    def remove(self, i): self.get_child().get_child().remove(i)

class Prompt(PopupDialog):
    body = GObject.Property(type=str)
    body_use_markup = GObject.Property(type=bool, default=False)
    close_response = GObject.Property(type=str, default="close")
    default_response = GObject.Property(type=str)
    extra_child = GObject.Property(type=Gtk.Widget)
    heading = GObject.Property(type=str)
    heading_use_markup = GObject.Property(type=bool, default=False)
    prefer_wide_layout = GObject.Property(type=bool, default=False)

    callback = GObject.Property(type=object)
    responses = GObject.Property(type=object)
    responses_labels = GObject.Property(type=object)
    responses_appearances = GObject.Property(type=object)
    confirm_callback = GObject.Property(type=bool, default=True)

    DEFAULT = 0
    SUGGESTED = 1
    DESTRUCTIVE = 2
    def __init__(self, appearance=None, **kwargs):
        kwargs.setdefault("responses", ("cancel", "confirm"))
        kwargs.setdefault("responses_appearances", {})
        kwargs.setdefault("responses_labels", {})
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        super().__init__(content=Gtk.WindowHandle(child=box), **kwargs)
        for i in ("responses", "responses-appearances", "responses-labels", "prefer-wide-layout"): self.connect(f"notify::{i}", self.__class__.response_area_change)
        message_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["message-area"])
        heading = Title(css_classes=["title-3"])
        body = Title(css_classes=["body"])
        for i, w in (("heading", heading), ("body", body)):
            self.bind_property(i, w, "label", DEFAULT_BIND)
            self.bind_property(i + "-use-markup", w, "use-markup", DEFAULT_BIND)
            w.bind_property("label", w, "visible", DEFAULT_BIND, bool_bind)
        child = Bin(css_classes=["child"])
        self.bind_property("extra-child", child, "child", DEFAULT_BIND)
        child.bind_property("child", child, "visible", DEFAULT_BIND, bool_bind)
        for i in (heading, body, child): message_area.append(i)
        box.append(message_area)
        self.response_area = Gtk.Box(css_classes=["response-area"])
        box.append(self.response_area)
        self.add_css_class("prompt")
        self.add_css_class("alert")
        if appearance == None:
            appearance = Prompt.SUGGESTED
        if self.responses:
            self.set_property("close-response", self.responses[0])
            self.set_response_appearance(self.responses[-1], appearance)
        Window.controller_init(self, self.window)
        Window.controller_init(self, self.dialog)

    @staticmethod
    def do_close(w):
        self = PopupDialog.get_self(w)
        if getattr(self, "responding", False): return
        if self and self.responses: self.respond(self.close_response)
        PopupDialog.do_close(w)

    def set_response_appearance(self, id, appearance):
        self.responses_appearances[id] = appearance
        self.response_area_change()

    def set_response_label(self, id, label):
        self.responses_labels[id] = label
        self.response_area_change()

    def response_area_change(self, *_):
        while self.response_area.get_first_child(): self.response_area.get_first_child().unparent()
        self.response_area.set_orientation(Gtk.Orientation.HORIZONTAL if self.prefer_wide_layout or (self.responses and len(self.responses) == 2) else Gtk.Orientation.VERTICAL)
        if not self.responses: return
        for i in self.responses:
            b = Button(hexpand=True, name=i, label=self.responses_labels.get(i, i.title()), callback=self.__class__.button_callback)
            appearance = self.responses_appearances.get(i, self.__class__.DEFAULT)
            if appearance == self.__class__.SUGGESTED: b.add_css_class("suggested-action")
            if appearance == self.__class__.DESTRUCTIVE: b.add_css_class("destructive-action")
            self.response_area.append(b)

    @staticmethod
    def on_key_pressed(e, kv, *_):
        if kv == Gdk.KEY_Escape:
            self = PopupDialog.get_self(e.get_widget())
            if self: self.respond(self.close_response)
            return True

    def respond(self, id):
        self.responding = True
        if self.confirm_callback:
            if id != self.close_response and self.callback: self.callback(self)
        elif self.callback: self.callback(self, id)
        self.close()
        self.responding = False

    def button_callback(b):
        self = PopupDialog.get_self(b)
        if self: self.respond(b.get_name())

class EntryPrompt(Prompt):
    default_text = GObject.Property(type=str)
    def __init__(self, callback=None, multiline=False, appearance=Prompt.SUGGESTED, password=False, uri=False, uri_multiple=True, **kwargs):
        if uri: kwargs.setdefault("heading", "Open URIs")
        extra_child = URIRow(multiple=uri_multiple) if uri else PasswordRow(title="Password") if password else EntryRow(single_line=not multiline)
        if isinstance(extra_child, PreferencesRow):
            extra_child.connect("activate", self.__class__.activate)
            g = RowsGroup()
            g.add(extra_child)
            extra_child = g
        kwargs["extra_child"] = extra_child
        Prompt.__init__(self, callback=callback, appearance=appearance, **kwargs)
        self.add_css_class("entry-prompt")

    def get_child(self): return self.get_extra_child().get_row(0) if isinstance(self.get_extra_child(), RowsGroup) else self.get_extra_child()

    def get_text(self): return self.get_child().get_buffer().get_property("text") if isinstance(self.get_child(), Gtk.TextView) else self.get_child().get_text()

    def set_text(self, v=""): return self.get_child().get_buffer().set_property("text", v or "") if isinstance(self.get_child(), Gtk.TextView) else self.get_child().set_text(v or "")

    @staticmethod
    def on_map(w):
        self = PopupDialog.get_self(w)
        if self:
            if isinstance(self.get_child(), Gtk.Editable) or isinstance(self.get_child(), EntryRow): self.get_child().set_text(self.default_text or "")
            else: self.get_child().get_buffer().set_text(self.default_text or "")
            if self.get_mapped(): self.get_child().grab_focus()

    @staticmethod
    def activate(e):
        e.get_ancestor(Dialog).emit("response", "confirm")
        e.get_ancestor(Dialog).close()

class PreferencesRow(Object, Gtk.ListBoxRow):
    title = GObject.Property(type=str)
    title_selectable = GObject.Property(type=str)
    use_markup = GObject.Property(type=bool, default=False)
    use_underline = GObject.Property(type=bool, default=False)

class ActionRow(PreferencesRow):
    activatable_widget = GObject.Property(type=Gtk.Widget)
    subtitle = GObject.Property(type=str)

    @GObject.Signal
    def activated(self): return self.do_activate()

    def __init__(self, **kwargs):
        child = WrapBox(child_spacing=8, line_spacing=8, css_classes=["header"], valign=Gtk.Align.CENTER)
        self.add_suffix = child.append
        self.add_prefix = child.prepend
        self.remove = child.remove
        kwargs.setdefault("activatable", False)
        kwargs.setdefault("selectable", True)
        super().__init__(child=child, **kwargs)
        self.add_css_class("action")
        title_box = Gtk.Box(valign=Gtk.Align.CENTER, orientation=Gtk.Orientation.VERTICAL, hexpand=True, css_classes=["title"])
        title = Title(ellipsize=True, css_classes=["title"])
        subtitle = Title(ellipsize=True, css_classes=["subtitle"])
        self.bind_property("title", title, "label", DEFAULT_BIND)
        self.bind_property("subtitle", subtitle, "label", DEFAULT_BIND)
        for i in (title, subtitle):
            i.bind_property("label", i, "visible", DEFAULT_BIND, bool_bind)
            self.bind_property("use-markup", i, "use-markup", DEFAULT_BIND)
            title_box.append(i)
        child.append(title_box)
        e = Gtk.GestureClick(button=0)
        e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        e.set_propagation_limit(Gtk.PropagationLimit.NONE)
        e.connect("released", self.__class__.emit_activate, "released")
        self.add_controller(e)
        self.connect("activate", self.__class__.emit_activate)

    def emit_activate(e, *_): (e if isinstance(e, Gtk.Widget) else e.get_widget()).emit("activated")

    def do_activate(self):
        if self.activatable_widget: self.activatable_widget.emit("mnemonic-activate", False)

class ShortcutLabel(Gtk.Box):
    shortcut = GObject.Property(type=str)
    disabled_text = GObject.Property(type=str, default="No Shortcut")
    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "shortcut-label")
        super().__init__(**kwargs)
        self.connect("notify::shortcut", self.__class__.do)
        self.do()

    def do(self, *_):
        while self.get_first_child(): self.get_first_child().unparent()
        if self.shortcut:
            for shortcut in self.shortcut.split(" "):
                if isinstance(self.get_last_child(), Gtk.Box): self.append(Gtk.Label(css_classes=["dimmed"], label="/"))
                box = Gtk.Box()
                if "..." in shortcut:
                    for i in shortcut.split("..."):
                        success, key, mods = Gtk.accelerator_parse(i)
                        if success:
                            for it in Gtk.accelerator_get_label(key, mods).split("+"): box.append(Gtk.Label(css_classes=["keycap"], label=it))
                        else: print("Shortcout:", i, "not valid")
                        if box.get_last_child().get_label() != "...": box.append(Gtk.Label(css_classes=["dimmed"], label="..."))
                    box.get_last_child().unparent()
                else:
                    success, key, mods = Gtk.accelerator_parse(shortcut)
                    if success:
                        for i in Gtk.accelerator_get_label(key, mods).split("+"): box.append(Gtk.Label(css_classes=["keycap"], label=i))
                    else: print("Shortcout:", shortcut, "not valid")
                self.append(box)
        else:
            l = Gtk.Label(css_classes=["dimmed"])
            self.bind_property("disabled-text", l, "label", DEFAULT_BIND)
            self.append(l)

class ShortcutRow(ActionRow):
    shortcut = GObject.Property(type=str)
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.add_css_class("shortcut-row")
        l = ShortcutLabel()
        self.bind_property("shortcut", l, "shortcut", DEFAULT_BIND)
        self.add_suffix(l)

class PageRow(ActionRow):
    def __init__(self, **kwargs):
        super().__init__(activatable=True, **kwargs)
        self.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))

    def do_activate(self):
        page = self.get_name() if self.get_name() != f"Utils+{self.__class__.__name__}" else self.get_title()
        view = self.get_ancestor(NavigationView)
        if page and view: view.set_visible_child_name(page)

class LinkRow(ActionRow):
    link = GObject.Property(type=str)
    def __init__(self, **kwargs):
        super().__init__(activatable=True, **kwargs)
        self.add_suffix(Gtk.Image(icon_name="external-link-symbolic"))
        self.bind_property("link", self, "tooltip-text", DEFAULT_BIND)

    def do_activate(self): launch(self.link)

class ExpanderRow(PreferencesRow):
    subtitle = GObject.Property(type=str)

    @GObject.Property(type=bool, default=False)
    def enable_expansion(self): return getattr(self, "_enable_expansion", False)

    @enable_expansion.setter
    def enable_expansion(self, value):
        self._enable_expansion = value
        if self.enable_expansion: self.set_state_flags(Gtk.StateFlags.CHECKED, False)
        else: self.unset_state_flags(Gtk.StateFlags.CHECKED)

    expanded = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs):
        child = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        super().__init__(selectable=False, focusable=False, activatable=False, child=child, **kwargs)
        listbox = Gtk.ListBox(hexpand=True, selection_mode=Gtk.SelectionMode.NONE)
        a = ActionRow(selectable=False, activatable=True)
        a.add_css_class("header")
        a.connect("activated", self.__class__.activated)
        i = Gtk.Image(css_classes=["expander-row-arrow"], icon_name="go-up-symbolic")
        a.add_suffix(i)
        self.bind_property("title", a, "title", DEFAULT_BIND)
        self.bind_property("subtitle", a, "subtitle", DEFAULT_BIND)
        listbox.append(a)
        child.append(listbox)
        self.listbox = Gtk.ListBox(css_classes=["nested"], hexpand=True, selection_mode=Gtk.SelectionMode.NONE)
        self.add_prefix = a.add_prefix
        self.add_suffix = a.add_suffix
        self.add_row = self.listbox.append
        self.remove = self.listbox.remove
        r = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP, child=self.listbox)
        r.bind_property("child-revealed", self, "expanded", DEFAULT_BIND)
        self.bind_property("enable-expansion", r, "reveal-child", SYNC_BIND)
        child.append(r)
        self.add_css_class("expander")

    @staticmethod
    def activated(r):
        self = r.get_ancestor(ExpanderRow)
        if self:
            self.enable_expansion = not self.enable_expansion

class ButtonRow(PreferencesRow):
    end_icon_name = GObject.Property(type=str)
    start_icon_name = GObject.Property(type=str)

    @GObject.Signal
    def activated(self): return

    def __init__(self, **kwargs):
        box = Gtk.Box(halign=Gtk.Align.CENTER)
        super().__init__(child=box, activatable=True, **kwargs)
        self.add_css_class("button")
        i = Gtk.Image(valign=Gtk.Align.CENTER, css_classes=["start", "icon"])
        self.bind_property("start-icon-name", i, "icon-name", DEFAULT_BIND)
        box.append(i)
        i = Gtk.Label(css_classes=["title"])
        self.bind_property("title", i, "label", DEFAULT_BIND)
        box.append(i)
        i = Gtk.Image(valign=Gtk.Align.CENTER, css_classes=["end", "icon"])
        self.bind_property("end-icon-name", i, "icon-name", DEFAULT_BIND)
        box.append(i)
        e = Gtk.GestureClick(button=0)
        e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        e.set_propagation_limit(Gtk.PropagationLimit.NONE)
        e.connect("released", self.__class__.do_clicked, "released")
        self.add_controller(e)

    def do_clicked(e, *_): e.get_widget().emit("activated")

    def do_activate(self): self.emit("activated")

class SpinRow(ActionRow):
    adjustment = GObject.Property(type=Gtk.Adjustment)
    climb_rate = GObject.Property(type=float)
    digits = GObject.Property(type=int)
    numeric = GObject.Property(type=bool, default=False)
    snap_to_ticks = GObject.Property(type=bool, default=False)
    update_policy = GObject.Property(type=Gtk.SpinButtonUpdatePolicy, default=Gtk.SpinButtonUpdatePolicy.ALWAYS)
    value = GObject.Property(type=float)
    wrap = GObject.Property(type=bool, default=False)

    @classmethod
    def new_with_range(cls, *args):
        new = SpinRow(Gtk.SpinButton.new_with_range(*args))
        return new

    def __init__(self, spin_button=None, **kwargs):
        super().__init__(**kwargs)
        self.spin_button = spin_button or Gtk.SpinButton()
        self.spin_button.get_first_child().set_properties(xalign=1, halign=Gtk.Align.END)
        for i in ("adjustment", "climb-rate", "digits", "numeric", "snap-to-ticks", "update-policy", "value", "wrap"):
            attr = i.replace("-", "_")
            setattr(self, f"get_{attr}", getattr(self.spin_button, f"get_{attr}"))
            if spin_button: self.spin_button.bind_property(i, self, i, SYNC_BIND)
            else: self.bind_property(i, self.spin_button, i, SYNC_BIND)
            setattr(self, f"set_{attr}", getattr(self.spin_button, f"set_{attr}"))
        self.configure = self.spin_button.configure
        self.update = self.spin_button.update
        self.add_suffix(self.spin_button)

class ComboRow(ActionRow):
    enable_search = GObject.Property(type=bool, default=False)
    factory = GObject.Property(type=Gtk.ListItemFactory)
    header_factory = GObject.Property(type=Gtk.ListItemFactory)
    list_factory = GObject.Property(type=Gtk.ListItemFactory)
    model = GObject.Property(type=Gio.ListModel)
    search_match_mode = GObject.Property(type=Gtk.StringFilterMatchMode, default=Gtk.StringFilterMatchMode.PREFIX)
    selected = GObject.Property(type=GObject.GType.from_name("guint"), default=Gtk.INVALID_LIST_POSITION)
    selected_item = GObject.Property(type=GObject.Object)
    use_subtitle = GObject.Property(type=bool, default=False)

    def __init__(self, expression=None, **kwargs):
        self.drop_down = Gtk.DropDown(valign=Gtk.Align.CENTER)
        self.drop_down.get_first_child().set_focusable(False)
        for i in ("map", "notify::model", "notify::selected-item"): self.drop_down.connect(i, self.__class__.sync_drop_down)
        kwargs.setdefault("factory", self.drop_down.get_factory())
        self.popover = self.drop_down.get_last_child()
        self.popover.search = self.drop_down.get_template_child(Gtk.DropDown, "search_entry")
        super().__init__(activatable=True, activatable_widget=self.popover.search, **kwargs)
        self.popover.set_properties(has_arrow=True, halign=Gtk.Align.CENTER)
        self.connect("activated", self.__class__.activated)
        self.add_css_class("combo")
        for i in ("enable-search", "expression", "factory", "header-factory", "list-factory", "model", "search-match-mode", "selected", "selected-item"):
            attr = i.replace("-", "_")
            setattr(self, f"get_{attr}", getattr(self.drop_down, f"get_{attr}"))
            if i == "expression": setattr(self, f"set_{attr}", getattr(self.drop_down, f"set_{attr}"))
            elif i.endswith("item"): self.drop_down.bind_property(i, self, i, DEFAULT_BIND)
            else:
                self.bind_property(i, self.drop_down, i, SYNC_BIND)
                setattr(self, f"set_{attr}", getattr(self.drop_down, f"set_{attr}"))
        self.set_expression(expression)
        self.add_suffix(self.drop_down)

    @staticmethod
    def activated(self):
        self.popover.popup()
        self.popover.search.grab_focus()
        Task.invoke(self.popover.search.grab_focus)
        return True

    @staticmethod
    def sync_drop_down(drop_down, *_):
        b = drop_down.get_template_child(Gtk.DropDown, "button_item")
        if b and b.get_first_child(): b.get_first_child().get_first_child().set_properties(ellipsize=Pango.EllipsizeMode.NONE, wrap=True)

class SwitchRow(ActionRow):
    active = GObject.Property(type=bool, default=False)
    def __init__(self, **kwargs):
        super().__init__(activatable=True, **kwargs)
        self.connect("activated", self.__class__.activated)
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.add_suffix(self.switch)
        self.bind_property("active", self.switch, "active", SYNC_BIND)

    def activated(self): self.switch.emit("activate")

class LabelRow(ActionRow):
    label = GObject.Property(type=str)
    def __init__(self, title="", subtitle="", label="", **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, title=title, subtitle=subtitle)
        if not "selectable" in kwargs:
            kwargs["selectable"] = True
        self.label = label
        self.add_css_class("label-row")
        label = Gtk.Label(**kwargs)
        self.add_suffix(label)
        self.bind_property("label", label, "label", DEFAULT_BIND)

class DateRow(ActionRow):
    date = GObject.Property(type=GLib.DateTime)

    def __init__(self, **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, **kwargs)
        self.add_css_class("date")
        if not self.date:
            self.date = GLib.DateTime.new_now_local()
        calendar = Gtk.Calendar()
        self.bind_property("date", calendar, "date", DEFAULT_BIND)
        calendar.connect("notify::date", self.__class__.date_changed)
        box = Gtk.Box(css_classes=["linked"], halign=Gtk.Align.END, valign=Gtk.Align.CENTER)
        h = Gtk.Entry(tooltip_text="Hour")
        m = Gtk.Entry(tooltip_text="Minute")
        s = Gtk.Entry(tooltip_text="Seconds")
        for i in (h, m, s, Button(t=Gtk.MenuButton, icon_name="x-office-calendar", popover=Gtk.Popover(child=calendar), tooltip_text="Date")):
            if isinstance(i, Gtk.Entry):
                i.set_properties(max_length=2, input_purpose=Gtk.InputPurpose.DIGITS)
                self.bind_property("date", i, "text", SYNC_BIND, self.__class__.number_bind, self.__class__.number_bind)
            i.set_properties(valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
            box.append(i)
        self.add_suffix(Clamp(maximum_size=140, child=box))

    @staticmethod
    def date_changed(calendar, prop):
        date = calendar.get_date()
        self = calendar.get_ancestor(DateRow)
        self.date = GLib.DateTime.new(self.date.get_timezone(), date.get_year(), date.get_month(), date.get_day_of_month(), self.date.get_hour(), self.date.get_minute(), self.date.get_second())

    @staticmethod
    def number_bind(b, v):
        l = b.get_property("target")
        if isinstance(v, str):
            if not v.isdigit(): return b.get_property("source").get_date()
            date = b.get_property("source").get_date()
            if not date: return
            tz = date.get_timezone()
            date = date.to_local()
            n = int(v)
            hour = date.get_hour()
            minute = date.get_minute()
            seconds = date.get_second()
            if l.get_tooltip_text() == "Hour":
                hour = max(0, min(n, 23))
            else:
                if l.get_tooltip_text() == "Minute":
                    minute = max(0, min(n, 59))
                if l.get_tooltip_text() == "Seconds":
                    seconds = max(0, min(n, 59))
            return GLib.DateTime.new(date.get_timezone(), date.get_year(), date.get_month(), date.get_day_of_month(), hour, minute, seconds).to_timezone(tz)
        elif isinstance(v, GLib.DateTime):
            v = v.to_local()
            if l.get_tooltip_text() == "Hour": return f"{v.get_hour():02d}"
            if l.get_tooltip_text() == "Minute": return f"{v.get_minute():02d}"
            if l.get_tooltip_text() == "Seconds": return f"{v.get_second():02d}"
        return ""

class Tag(Gtk.Button):
    tag = GObject.Property(type=str)
    def __init__(self, tagrow=None, tag="", close=True, css_name="tag"):
        box = Gtk.Box()
        super().__init__(child=box, focusable=bool(tagrow.activate) if tagrow else False, halign=Gtk.Align.START, css_name=css_name)
        self.tag = tag
        l = Title(ellipsize=True)
        self.bind_property("tag", l, "label", DEFAULT_BIND)
        box.append(l)
        if close: box.append(Button(css_name="remove", callback=self.__class__.remove, css_classes=("circular",), icon_name="window-close"))
        if tagrow: tagrow.wrapbox.append(self)

    @staticmethod
    def do_clicked(b):
        self = b.get_ancestor(TagRow)
        if not self: return
        w = self.get_root().get_focus()
        if w == b:
            if self.activate: self.activate(b, 1)
        else: b.__class__.remove(w)

    @staticmethod
    def remove(b):
        if not b: return
        self = b.get_ancestor(TagRow)
        if not self: return
        tag = b.get_ancestor(Tag)
        self.set_property("tags", [i.tag for i in self.wrapbox if isinstance(i, Tag) and not i == tag])

class TagRow(PreferencesRow):
    @GObject.Property(type=GObject.Strv)
    def tags(self): return getattr(self, "_tags", [])

    @tags.setter
    def tags(self, value):
        if self.allow_duplicates:
            self._tags = value
        else:
            self._tags = []
            for i in value:
                if not i in self._tags: self._tags.append(i)
        Task.invoke(self.sync_tags)

    allow_duplicates = GObject.Property(type=bool, default=False)
    new = GObject.Property(type=Gtk.Button)
    button = GObject.Property(type=Gtk.Button)
    wrapbox = GObject.Property(type=WrapBox)
    prompt = GObject.Property(type=GObject.Object)
    tag = GObject.Property(type=str)
    tag_class = GObject.Property(type=object)

    def __init__(self, tags=None, activate=None, drag=True, **kwargs):
        self.activate = activate
        kwargs.setdefault("title", "Tag")
        kwargs.setdefault("tag_class", Tag)
        super().__init__(overflow=Gtk.Overflow.HIDDEN, focusable=False, activatable=False, **kwargs)
        self.add_css_class("tags")
        self.new = Button(callback=self.__class__.button_activate, css_classes=("circular",), tooltip_text="Add", icon_name="list-add")
        self.button, self.wrapbox = Button(overflow=Gtk.Overflow.HIDDEN, callback=self.__class__.button_activate, css_classes=("flat",), child=Gtk.Box(halign=Gtk.Align.CENTER)), WrapBox(child_spacing=4, line_spacing=4)
        self.wrapbox.tag = Gtk.Label(css_name="drag-tag")
        self.button.get_child().append(Gtk.Image(icon_name="list-add-symbolic"))
        self.button.get_child().append(Gtk.Label(css_classes=("heading",), label=f"Add {self.title}"))
        if drag:
            d = Gtk.DragSource(actions=Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
            for i in ("prepare", "drag-begin", "drag-end"): d.connect(i, getattr(self.__class__, i.replace("-", "_")))
            self.wrapbox.add_controller(d)
            d = Gtk.DropTarget(preload=True, actions=Gdk.DragAction.COPY | Gdk.DragAction.MOVE, formats=Gdk.ContentFormats.parse("gchararray"))
            for it in ("drop", "motion"): d.connect(it, getattr(self.__class__, it))
            self.wrapbox.add_controller(d)
        click = Gtk.GestureClick(button=0, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        click.connect("released", self.__class__.tagrow_clicked)
        self.add_controller(click)
        self.tags = tags

    def sync_tags(self):
        self.wrapbox.remove_all()
        self.set_child(self.wrapbox if self.tags else self.button)
        for i in self.tags: self.tag_class(self, i)
        self.wrapbox.append(self.new)
        self.take_focus()

    def grab_focus(self):
        if self.button.get_mapped(): self.button.grab_focus()
        elif self.wrapbox.get_last_child(): self.wrapbox.get_last_child().grab_focus()

    def take_focus(self):
        if self.prompt and self.prompt.get_mapped(): self.prompt.get_extra_child().grab_focus()
        elif self.get_mapped(): self.grab_focus()

    @staticmethod
    def button_activate(b):
        self = b.get_ancestor(TagRow)
        if not self: return
        if not self.prompt:
            self.prompt = EntryPrompt(callback=self.__class__.prompt_activate, heading=f"New {self.tag or self.title.rstrip('s')}")
            self.prompt.tagrow = self
        self.prompt.present(self.get_root())
        self.take_focus()

    @staticmethod
    def prepare(e, x, y):
        w = e.get_widget().pick(x, y, Gtk.PickFlags.DEFAULT)
        e.get_widget().tag = w = w.get_ancestor(e.get_widget().get_ancestor(TagRow).tag_class) if w else None
        if not w:
            e.set_actions(Gdk.DragAction.NONE)
            return
        c = Gdk.ContentProvider.new_for_value(w.tag)
        e.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        e.set_content(c)
        return c

    @staticmethod
    def drag_begin(e, d):
        if e.get_widget().tag: Gtk.DragIcon.get_for_drag(d).set_child(e.get_widget().get_ancestor(TagRow).tag_class(tag=e.get_widget().tag.tag, close=False, css_name="drag-tag"))

    @staticmethod
    def drag_end(e, d=None, de=None):
        if hasattr(e, "set_content"): e.set_content(None)
        e.get_widget().tag = None
        e.get_widget().get_ancestor(TagRow).remove_css_class("drag-move")
        e.get_widget().get_ancestor(TagRow).sync_tags()

    @staticmethod
    def drop(e, v, x, y):
        self = e.get_widget().get_ancestor(TagRow)
        if v in self.tags:
            self.tags = [i.tag for i in self.wrapbox if isinstance(i, self.tag_class)]
        else: self.tags.append(v)
        self.__class__.drag_end(e)
        return True

    @staticmethod
    def motion(e, x, y):
        if e.get_widget().tag:
            h = e.get_widget().pick(x, y, Gtk.PickFlags.DEFAULT)
            h = h.get_ancestor(e.get_widget().get_ancestor(TagRow).tag_class) if h else None
            context_widget = e.get_widget().tag
            if h and h != context_widget:
                h = h.get_prev_sibling() or h
                if h == context_widget:
                    h = h.get_next_sibling() or h.get_prev_sibling()
                if h == e.get_widget().get_first_child():
                    context_widget.unparent()
                    e.get_widget().prepend(context_widget)
                else: e.get_widget().reorder_child_after(context_widget, h)
                e.get_widget().get_ancestor(TagRow).add_css_class("drag-move")
            return Gdk.DragAction.MOVE
        e.get_widget().get_ancestor(TagRow).remove_css_class("drag-move")
        return Gdk.DragAction.COPY

    @staticmethod
    def prompt_activate(d):
        d.tagrow.set_property("tags", d.tagrow.tags + [d.get_text()])
        d.close()

    @staticmethod
    def tagrow_clicked(e, n, x, y):
        self = e.get_widget()
        w = self.pick(x, y, Gtk.PickFlags.DEFAULT)
        if e.get_current_button() == 1:
            if isinstance(w, WrapBox): self.__class__.button_activate(w)
            return False
        if w and w.get_ancestor(self.tag_class) and self.activate:
            self.activate(w.get_ancestor(self.tag_class), e.get_current_button())
            return True
        return False

class MenuFontRow(Gtk.Box):
    def __init__(self, label, name):
        name = name.replace("-", "_")
        super().__init__(css_name="menu-font-row", name=name)
        self.append(Gtk.Label(label=label))
        self.append(Gtk.FontDialogButton(dialog=Gtk.FontDialog(modal=False), hexpand=True, halign=Gtk.Align.END))

class MenuColorRow(Gtk.Box):
    def __init__(self, label, name):
        name = name.replace("-", "_")
        super().__init__(css_name="menu-color-row", name=name)
        self.append(Gtk.Label(label=label))
        self.append(Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(modal=False), hexpand=True, valign=Gtk.Align.CENTER, halign=Gtk.Align.END))

class MenuSpinRow(Gtk.Box):
    def __init__(self, parent, label, name, value=0, step_increment=1):
        name = name.replace("-", "_")
        super().__init__(css_name="menu-spin-row", name=name)
        self.append(Gtk.Label(label=label))
        prop = parent.__class__.find_property(name)
        self.append(Gtk.SpinButton(digits=len(str(prop.default_value)) - 1 if isinstance(prop.default_value, float) else 1, halign=Gtk.Align.END, hexpand=True, adjustment=Gtk.Adjustment.new(prop.default_value, prop.minimum, prop.maximum, step_increment, 0, 0)))
        parent.bind_property(prop.name, self.get_last_child(), "value", SYNC_BIND)

class TextRow(PreferencesRow):
    text = GObject.Property(type=str)
    text_widget = GObject.Property(type=Gtk.TextView)
    def __init__(self, title=""):
        text = Gtk.TextView(accepts_tab=False, wrap_mode=Gtk.WrapMode.WORD_CHAR, justification=Gtk.Justification.CENTER, vscroll_policy=Gtk.ScrollablePolicy.NATURAL, vexpand=True)
        overlay = Gtk.Overlay(child=text)
        super().__init__(overflow=Gtk.Overflow.HIDDEN, selectable=True, focusable=False, activatable=True, title=title, child=overlay)
        self.text_widget = text
        text.set_css_classes([])
        placeholder = Gtk.Label(can_target=False, can_focus=False, css_name="placeholder", label=title, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        overlay.add_overlay(placeholder)
        text.connect("notify::has-focus", self.__class__.text_changed)
        self.bind_property("text", self.text_widget.get_buffer(), "text", SYNC_BIND)
        self.connect("notify::text", self.__class__.text_changed)
        self.add_css_class("text")

    def do_activate(self): self.text_widget.grab_focus()

    @staticmethod
    def text_changed(self, b):
        self = self.get_ancestor(TextRow)
        if not self: return
        (self.add_css_class if self.get_text() else self.remove_css_class)("has-text")
        (self.add_css_class if self.text_widget.get_property("has-focus") else self.remove_css_class)("focused")

class EntryRow(PreferencesRow):
    text = GObject.Property(type=str)
    text_widget = GObject.Property(type=Gtk.Widget)
    placeholder = GObject.Property(type=Gtk.Label)
    button = GObject.Property(type=Gtk.Button)
    hide_button = GObject.Property(type=bool, default=True)
    show_apply_button = GObject.Property(type=bool, default=False)

    @GObject.Signal
    def apply(self): return

    def __init__(self, single_line=True, **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, selectable=False, focusable=False, activatable=True, child=Gtk.Box(hexpand=True), **kwargs)
        self.add_css_class("entry")
        if single_line:
            self.text_widget = Gtk.Text()
            self.set_position = self.text_widget.set_position
        else:
            self.text_widget = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        self.text_widget.set_css_classes([])
        self.placeholder = Gtk.Label(can_target=False, can_focus=False, focus_on_click=False, css_name="placeholder", valign=Gtk.Align.START, halign=Gtk.Align.START)
        self.placeholder.bind_property("label", self.placeholder, "visible", DEFAULT_BIND, bool_bind)
        self.bind_property("title", self.placeholder, "label", DEFAULT_BIND)
        ListBinding(self, "title", self, "css-classes", item="has-title")
        self.button = Button(can_focus=False, focusable=False, focus_on_click=False, icon_name="document-edit", css_classes=["flat"], tooltip_text="", callback=self.__class__.do_button)
        self.text_widget.connect("notify::has-focus", self.__class__.text_changed)
        self.button.connect("notify::has-focus", self.__class__.text_changed)
        self.bind_property("text", self.text_widget.get_buffer(), "text", SYNC_BIND)
        self.connect("notify::text", self.__class__.text_changed)
        self.apply_button = Button(focus_on_click=False, icon_name="object-select", css_classes=["suggested-action", "circular", "apply-button"], callback=self.__class__.button_apply)
        self.apply_button.connect("notify::has-focus", self.__class__.text_changed)
        self.box = Gtk.Box(css_classes=["suffixes"], valign=Gtk.Align.CENTER, halign=Gtk.Align.END)
        self.get_child().append(Gtk.Overlay(hexpand=True, child=self.text_widget, valign=Gtk.Align.CENTER))
        self.get_child().get_first_child().add_overlay(self.placeholder)
        self.get_child().append(self.box)
        for i in (self.apply_button, self.button): self.box.append(i)
        self.text_changed()

    def add_suffix(self, w): self.box.prepend(w)

    @staticmethod
    def button_apply(b):
        self = b.get_ancestor(EntryRow)
        if self: self.emit("apply")

    def do_activate(self):
        if self.get_root() and not (self.get_root().get_focus() and self.get_root().get_focus().get_ancestor(EntryRow) == self): self.text_widget.grab_focus()

    @staticmethod
    def do_button(b):
        self = b.get_ancestor(EntryRow)
        if self: self.text_widget.grab_focus()

    def text_changed(self, *_):
        self = self.get_ancestor(EntryRow)
        if not self: return
        (self.add_css_class if self.get_text() else self.remove_css_class)("has-text")
        (self.add_css_class if self.text_widget.get_property("has-focus") else self.remove_css_class)("focused")
        v = self.text_widget.get_property("has-focus")
        self.apply_button.set_visible((self.button.get_property("has-focus") or self.apply_button.get_property("has-focus") or v) and self.show_apply_button)
        if self.hide_button: self.button.set_visible(not self.apply_button.get_visible() and (not self.get_text() or not v))

class PasswordRow(EntryRow):
    def __init__(self, **kwargs):
        super().__init__(hide_button=False, **kwargs)
        self.text_widget.set_properties(input_purpose=Gtk.InputPurpose.PASSWORD, visibility=False)
        self.add_suffix(Button(css_classes=["flat"], callback=self.__class__.do_password_button, tooltip_text="Hide Text", focus_on_click=True, can_focus=True, focusable=True, bindings=[(None, "tooltip-text", None, "icon-name", DEFAULT_BIND, self.__class__.icon_bind), (None, "tooltip-text", self.text_widget, "visibility", DEFAULT_BIND, self.__class__.tooltip_bind)]))

    @staticmethod
    def do_password_button(b): b.set_tooltip_text(("Show" if "Hide" in b.get_tooltip_text() else "Hide") + " Text")

    @staticmethod
    def icon_bind(b, v): return "view-" + ("reveal" if "Show Text" in v else "conceal") + "-symbolic"

    @staticmethod
    def tooltip_bind(b, v): return v and "Show Text" in v

class URIRow(EntryRow):
    multiple = GObject.Property(type=bool, default=True)
    def __init__(self, multiple=True, placeholder="", **kwargs):
        super().__init__(hide_button=False, single_line=not multiple, multiple=multiple, **kwargs)
        self.set_title(placeholder or self.get_title() or "URI" + ("s" if self.multiple else ""))
        self.add_css_class("uri")
        if self.multiple: self.add_css_class("multiple")
        self.button.set_properties(icon_name="folder-open-symbolic", tooltip_text="Open File" + ("s" if self.multiple else ""), focus_on_click=True, can_focus=True, focusable=True)

    @staticmethod
    def do_button(b):
        self = b.get_ancestor(URIRow)
        if not self: return
        if self.multiple: Gtk.FileDialog().open_multiple(Window.current, None, self.__class__.do_open, self)
        else: Gtk.FileDialog().open(Window.current, None, self.__class__.do_open, self)

    @staticmethod
    def do_open(d, r, self):
        if self.multiple:
            try:
                l = str_to_list(self.get_text()) + [i.get_uri() for i in d.open_multiple_finish(r)]
            except:
                l = []
            ll = []
            for i in l:
                if not i in ll: ll.append(i)
            self.set_text(list_to_str(ll))
        else:
            try: self.set_text(d.open_finish(r).get_uri())
            except: self.set_text("")

class Toggle(Object, GObject.Object):
    child = GObject.Property(type=Gtk.Widget)
    description = GObject.Property(type=str)
    enabled = GObject.Property(type=bool, default=True)
    icon_name = GObject.Property(type=str)
    label = GObject.Property(type=str)
    name = GObject.Property(type=str)
    tooltip = GObject.Property(type=str)
    use_underline = GObject.Property(type=bool, default=False)

class ToggleGroup(Object, Gtk.Box):
    display_mode = GObject.Property(type=int, default=2)
    LABELS = 0
    ICONS = 1
    BOTH = 2

    active = GObject.Property(type=GObject.GType.from_name("guint"))

    @GObject.Property(type=str)
    def active_name(self): return self.toggles.get_selected_item().name if self.toggles.get_selected_item() else None

    @active_name.setter
    def active_name(self, value):
        for n in range(self.toggles.get_n_items()):
            if self.toggles.get_item(n).get_property("name") == value:
                self.active = n
                return
        self.active = Gtk.INVALID_LIST_POSITION

    can_shrink = GObject.Property(type=bool, default=True)

    toggles = GObject.Property(type=Gtk.SingleSelection)

    def __init__(self, toggles=None, **kwargs):
        kwargs.setdefault("css_name", "toggle-group")
        super().__init__(**kwargs)
        self.toggles = Gtk.SingleSelection()
        self.toggles.connect("notify::selected-item", self.__class__.selected_item_changed, self)
        for i in (toggles or []): self.add(i)
        self.bind_property("active", self.toggles, "selected", SYNC_BIND)
        self.toggles.connect("items-changed", self.__class__.toggles_items_changed, self)
        for i in ("display-mode",): self.connect(f"notify::{i}", self.__class__.do)
        Task.invoke(self.do)

    @staticmethod
    def selected_item_changed(a, b, self): self.notify("active-name")

    def do(self, *_):
        while self.get_first_child():
            i = self.get_first_child()
            for it in getattr(i, "bindings", []): it.unbind()
            i.unparent()
        if not self.toggles:
            self.active = Gtk.INVALID_LIST_POSITION
            return
        for n in range(self.toggles.get_n_items()):
            i = self.toggles.get_item(n)
            box = Gtk.Box(halign=Gtk.Align.CENTER)
            icon = Gtk.Image()
            icon.connect("notify::icon-name", self.__class__.button_css_update)
            label = Gtk.Label()
            label.connect("notify::label", self.__class__.button_css_update)
            child = Bin()
            for it in (icon, label, child): box.append(it)
            b = Button(callback=self.__class__.button_set_active, t=Gtk.ToggleButton, css_name="toggle", css_classes=["toggle"], child=box)
            b.n = n
            b.bindings = []
            b.bindings.append(icon.bind_property("icon-name", icon, "visible", DEFAULT_BIND, bool_bind))
            b.bindings.append(label.bind_property("label", label, "visible", DEFAULT_BIND, bool_bind))
            b.bindings.append(child.bind_property("child", child, "visible", DEFAULT_BIND, bool_bind))
            b.bindings.append(self.bind_property("active", b, "active", DEFAULT_BIND, self.__class__.active_bind))
            if self.display_mode in (self.__class__.BOTH, self.__class__.ICONS): b.bindings.append(i.bind_property("icon-name", icon, "icon-name", DEFAULT_BIND))
            if self.display_mode in (self.__class__.BOTH, self.__class__.LABELS): b.bindings.append(i.bind_property("label", label, "label", DEFAULT_BIND))
            b.bindings.append(i.bind_property("child", child, "child", DEFAULT_BIND))
            b.bindings.append(i.bind_property("tooltip", b, "tooltip-text", DEFAULT_BIND))
            b.bindings.append(i.bind_property("enabled", b, "sensitive", DEFAULT_BIND))
            b.bindings.append(i.bind_property("use-underline", b, "use-underline", DEFAULT_BIND))
            b.bindings.append(i.bind_property("name", b, "name", DEFAULT_BIND))
            Gtk.Box.append(self, b)
            if self.display_mode in (self.__class__.BOTH, self.__class__.LABELS) and not n == (self.toggles.get_n_items() - 1): Gtk.Box.append(self, Gtk.Separator())

    @staticmethod
    def toggles_items_changed(a, b, c, d=None, self=None): Task.invoke(self.do if self else d.do)

    @staticmethod
    def button_set_active(b, *_):
        self = b.get_ancestor(ToggleGroup)
        if not self or not b.get_active(): return
        n = b.n
        if n != self.active: Task.invoke(setattr, self, "active", n)

    @staticmethod
    def active_bind(b, v): return b.get_property("target").n == v

    @staticmethod
    def button_css_update(w, p):
        self = w.get_ancestor(Gtk.ToggleButton)
        icon, label, child = [i for i in self.get_child()]
        (self.add_css_class if icon.get_icon_name() else self.remove_css_class)("image-button")
        (self.add_css_class if label.get_label() else self.remove_css_class)("text-button")

    def add(self, t=None):
        if isinstance(t, Gtk.Widget): return Gtk.Box.append(self, t)
        if not isinstance(t, Toggle): return
        if not self.toggles.get_model(): self.toggles.set_model(List(Toggle))
        self.toggles.get_model().append(t)

    def remove(self, t=None):
        if isinstance(t, Gtk.Widget):
            if hasattr(t, "bindings"):
                for i in t.bindings: i.unbind()
                del t.bindings
            return Gtk.Box.remove(self, t)
        if not isinstance(t, Toggle): return
        for n in range(self.toggles.get_n_items()):
            i = self.toggles.get_item(n)
            if i == t: return self.toggles.get_model().remove(n)

    def remove_all(self): self.toggles.set_model(None)

class InlineViewSwitcher(ToggleGroup):
    @GObject.Property(type=Gtk.Widget)
    def stack(self): return getattr(self, "_stack", None)

    @stack.setter
    def stack(self, value):
        if self.stack == value: return
        self._stack = value
        b = getattr(self, "stack_bind", False)
        if b: b.unbind()
        if self.stack:
            self.toggles.set_model(Gtk.MapListModel.new(self.stack.get_pages(), self.__class__.page_to_toggle))
            self.stack_bind = self.stack.bind_property("visible-child", self, "active", SYNC_BIND, self.__class__.bind, self.__class__.bind)
        Task.invoke(self.do)

    def __init__(self, stack=None, **kwargs):
        super().__init__(**kwargs)
        self.stack = stack
        self.bind_property("display-mode", self, "css-classes", DEFAULT_BIND, self.__class__.css_bind)

    @staticmethod
    def bind(b, v):
        pages = b.get_property("source").get_pages()
        if not pages: return
        if type(v) == int: return pages.get_item(v).get_child()
        if not v: return 0
        for n in range(pages.get_n_items()):
            if pages.get_item(n).get_child() == v:
                Task.invoke(b.get_property("target").do)
                return n
        return 0

    @staticmethod
    def css_bind(b, v):
        self = b.get_property("source")
        return ["labels" if v == self.__class__.LABELS else "icons" if v == self.__class__.ICONS else "both"]

    @staticmethod
    def page_to_toggle(i):
        t = Toggle(name=i.get_name())
        i.bind_property("title", t, "tooltip", DEFAULT_BIND)
        i.bind_property("icon-name", t, "icon-name", DEFAULT_BIND)
        i.bind_property("title", t, "label", DEFAULT_BIND)
        return t

    @staticmethod
    def visible_changed(stack, b, self):
        visible = stack.get_visible_child_name()
        group = self.get_child()
        group.changing = True
        for i in group.get_toggles(): i.set_active(i.toggle.get_property("name") == visible)
        group.changing = False

    @staticmethod
    def do_change(group, c=None):
        self = group.get_parent()
        if not self or not self.stack: return
        if group.active != Gtk.INVALID_LIST_POSITION:
            pages = [i for i in self.stack.get_pages()]
            self.stack.set_visible_child(pages[int(group.active)].get_child())

class ToggleGroupRow(ActionRow):
    togglegroup = GObject.Property(type=ToggleGroup)
    active = GObject.Property(type=str)
    def __init__(self, toggles=None, **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, **kwargs)
        self.add_css_class("togglegroup")
        self.togglegroup = ToggleGroup(toggles=toggles, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.bind_property("active", self.togglegroup, "active-name", SYNC_BIND)
        self.add_suffix(self.togglegroup)

class ScaleRow(ActionRow):
    value = GObject.Property(type=float)
    def __init__(self, minimum=0, maximum=100, step=1, **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, **kwargs)
        self.add_css_class("scale")
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, minimum, maximum, step)
        scale.set_properties(hexpand=True, valign=Gtk.Align.CENTER)
        self.add_suffix(scale)
        self.bind_property("value", scale.get_adjustment(), "value", SYNC_BIND)

class ColorRow(ActionRow):
    button = GObject.Property(type=Gtk.ColorDialogButton)
    rgba = GObject.Property(type=Gdk.RGBA)
    with_alpha = GObject.Property(type=bool, default=True)

    def __init__(self, **kwargs):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, **kwargs)
        self.add_css_class("color")
        self.rgba = self.rgba or RGBA()
        dialog = Gtk.ColorDialog(modal=False)
        self.bind_property("with-alpha", dialog, "with-alpha", DEFAULT_BIND)
        self.button = Gtk.ColorDialogButton(dialog=dialog, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER)
        self.set_rgba = self.button.set_rgba
        self.get_rgba = self.button.get_rgba
        self.bind_property("rgba", self.button, "rgba", SYNC_BIND)
        self.add_suffix(self.button)

class FontRow(ActionRow):
    font_desc = GObject.Property(type=Pango.FontDescription)
    def __init__(self, title="", subtitle="", label="", font_desc="", button_kwargs=None, dialog_kwargs=None, **kwargs):
        if not dialog_kwargs:
            dialog_kwargs = {}
        if not button_kwargs:
            button_kwargs = {}
        super().__init__(overflow=Gtk.Overflow.HIDDEN, title=title, subtitle=subtitle, **kwargs)
        self.font_desc = font_desc or Pango.FontDescription.new()
        self.add_css_class("font-row")
        f = Gtk.FontDialogButton(valign=Gtk.Align.CENTER, dialog=Gtk.FontDialog(**dialog_kwargs), **button_kwargs)
        self.bind_property("font-desc", f, "font-desc", SYNC_BIND)
        self.add_suffix(f)

class Picture(Object, Gtk.Widget, Gtk.Scrollable):
    animation = GObject.Property(type=TimedAnimation)
    best_fit = GObject.Property(type=bool, default=True)
    hscroll_policy, vscroll_policy = GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM), GObject.Property(type=Gtk.ScrollablePolicy, default=Gtk.ScrollablePolicy.MINIMUM)
    hadjustment, vadjustment = GObject.Property(type=Gtk.Adjustment), GObject.Property(type=Gtk.Adjustment)

    shortcuts = {
        "Move Up": "<shift>w <shift>Up",
        "Move Down": "<shift>s <shift>Down",
        "Move Left": "a Left",
        "Move Right": "d Right",
        "Zoom In": "w Up",
        "Zoom Out": "s Down"
    }

    @GObject.Property(type=Gdk.Paintable)
    def paintable(self): return self._paintable

    @paintable.setter
    def paintable(self, paintable):
        self._paintable = paintable
        if paintable:
            paintable.connect("invalidate-contents", queue_draw, self)
            paintable.connect("invalidate-size", self.__class__.paintable_size_changed, self)
        self.zoom = 0

    @GObject.Property(type=float)
    def zoom(self): return self._zoom

    @zoom.setter
    def zoom(self, zoom):
        if not self.get_mapped() or self.get_width() == 0 or self.get_height() == 0: return
        zoom = min(max(zoom, self.zoom_level_best_fit()), 20)
        if zoom == self.zoom: return
        cur_x, cur_y = self.mouse if self.mouse != None else (self.get_width() / 2, self.get_height() / 2)
        img_x, img_y = self.mouse_target if self.mouse_target else self.widget_to_img_coord((self.get_width() / 2, self.get_height() / 2))
        self.best_fit = round(zoom, 2) == round(self.zoom_level_best_fit(), 2)
        self._zoom = zoom
        self.configure_adjustments()
        self.hadjustment.set_value(max(0, (img_x * zoom) - cur_x))
        self.vadjustment.set_value(max(0, (img_y * zoom) - cur_y))
        self.queue_draw()

    def __init__(self, **kwargs):
        self._paintable = self.mouse = self.mouse_target = None
        self._zoom = 0
        motion = Gtk.EventControllerMotion(propagation_limit=Gtk.PropagationLimit.NONE, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        for i in ("enter", "motion"): motion.connect(i, self.__class__.update_mouse)
        motion.connect("leave", self.__class__.reset_mouse)
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.set_properties(propagation_limit=Gtk.PropagationLimit.NONE, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self.__class__.do_scroll)
        drag = Gtk.GestureDrag(button=0)
        drag.connect("drag-begin", self.__class__.drag_begin)
        drag.connect("drag-update", self.__class__.drag_update)
        drag.connect("drag-end", self.__class__.drag_end)
        e = Gtk.EventControllerKey()
        e.connect("key-pressed", self.__class__.on_key_pressed)
        super().__init__(css_name=self.__class__.__name__.lower(), focusable=True, overflow=Gtk.Overflow.HIDDEN, hexpand=True, vexpand=True, **kwargs)
        for i in (e, motion, scroll, drag): self.add_controller(i)
        self.animation = TimedAnimation(widget=self, duration=200, target=self.set_zoom)
        self.animation.connect("done", self.__class__.reset_mouse_target)
        for i in ("vadjustment", "hadjustment"): self.connect(f"notify::{i}", self.__class__.adjustment_changed)

    @staticmethod
    def on_key_pressed(e, v, kc, s):
        self = e.get_widget()
        h = (Gdk.KEY_W, Gdk.KEY_S, Gdk.KEY_w, Gdk.KEY_s, Gdk.KEY_Up, Gdk.KEY_Down)
        if not Gdk.ModifierType.SHIFT_MASK in s and v in h:
            self.do_zoom(1 if v in (Gdk.KEY_s, Gdk.KEY_Down) else -1, f=1.3)
            return True
        return ScrolledWindow.on_key_pressed(e, v, kc, Gdk.ModifierType.NO_MODIFIER_MASK if v in h else s)

    def do_size_allocate(self, w, h, b):
        if self.best_fit:
            self.animation.pause()
            self._zoom = self.zoom_level_best_fit()
        self.configure_adjustments()

    def do_snapshot(self, snapshot):
        if not self.paintable: return
        if hasattr(self.paintable, "snapshot_symbolic"): self.paintable.snapshot_symbolic(snapshot, self.get_width(), self.get_height(), tuple())
        else: snapshot.translate(Graphene.Point.init(Graphene.Point(), -(self.hadjustment.get_value() - (self.hadjustment.get_upper() - self.image_displayed_width()) / 2), -(self.vadjustment.get_value() - (self.vadjustment.get_upper() - self.image_displayed_height()) / 2)))
        snapshot.translate(Graphene.Point.init(Graphene.Point(), self.image_rendering_x(), self.image_rendering_y()))
        if not hasattr(self.paintable, "snapshot_symbolic"):
            rr = Gsk.RoundedRect()
            Gsk.RoundedRect.init_from_rect(rr, Graphene.Rect.init(Graphene.Rect(), 0, 0, self.image_displayed_width(), self.image_displayed_height())
, 13)
            snapshot.push_rounded_clip(rr)
            self.paintable.snapshot(snapshot, self.image_displayed_width(), self.image_displayed_height())
            snapshot.pop()

    def configure_adjustments(self):
        if not self.paintable: return
        w, h = self.image_displayed_width(), self.image_displayed_height()
        for a, v, d in ((self.hadjustment, w, self.get_width()), (self.vadjustment, h, self.get_height())):
            if not a: continue
            a.configure(max(0, min(a.get_value(), max(v - d, 0))), 0, v, d * 0.1, d * 0.9, min(d, v),)

    def image_rendering_x(self): return round(max((self.get_width() - self.image_displayed_width()) / 2, 0))

    def image_rendering_y(self): return round(max((self.get_height() - self.image_displayed_height()) / 2, 0))

    def image_displayed_height(self): return (self.paintable.get_intrinsic_height() * round(self.zoom, 6)) - 20

    def image_displayed_width(self): return (self.paintable.get_intrinsic_width() * round(self.zoom, 6)) - 20

    def zoom_level_best_fit(self):
        if not self.paintable or isinstance(self.paintable, Gtk.SymbolicPaintable): return 1
        image_width, image_height = self.paintable.get_intrinsic_width(), self.paintable.get_intrinsic_height()
        if image_width == 0 or image_height == 0 or not self.get_mapped() or self.get_width() == 0 or self.get_height() == 0: return 1
        texture_aspect_ratio = image_width / image_height
        widget_aspect_ratio = self.get_width() / self.get_height()
        max_zoom_factor = 1
        return min(self.get_width() / image_width, max_zoom_factor) if texture_aspect_ratio > widget_aspect_ratio else min(self.get_height() / image_height, max_zoom_factor)

    def widget_to_img_coord(self, cur_coords):
        zoom = round(self.zoom, 6)
        cur_x, cur_y = cur_coords if cur_coords else (self.get_width() / 2, self.get_height() / 2)
        return ((cur_x - self.image_rendering_x() + self.hadjustment.get_value()) / zoom, (cur_y - self.image_rendering_y() + self.vadjustment.get_value()) / zoom)

    @staticmethod
    def drag_begin(e, x, y):
        self = e.get_widget()
        if not self.paintable or not self.get_parent(): return e.set_state(Gtk.EventSequenceState.DENIED)
        self.last_drag_value = (0, 0)
        if not self.hadjustment or not self.vadjustment or (0 >= min(self.hadjustment.get_value(), max(self.image_displayed_width() - self.get_width(), 0)) and 0 >= min(self.vadjustment.get_value(), max(self.image_displayed_height() - self.get_height(), 0))): e.set_state(Gtk.EventSequenceState.DENIED)
        else:
            self.get_parent().set_kinetic_scrolling(False)
            self.get_parent().set_kinetic_scrolling(True)
            self.set_cursor(Gdk.Cursor.new_from_name("grabbing", None))

    @staticmethod
    def drag_update(e, x, y):
        self = e.get_widget()
        if not self.paintable: return
        if self.last_drag_value:
            px, py = self.last_drag_value
            self.hadjustment.set_value(self.hadjustment.get_value() - x + px);
            self.vadjustment.set_value(self.vadjustment.get_value() - y + py);
        self.last_drag_value = x, y

    @staticmethod
    def drag_end(e, x, y):
        self = e.get_widget()
        self.set_cursor(None)
        self.last_drag_value = None

    @staticmethod
    def do_scroll(e, x, y):
        self = e.get_widget()
        if not self.paintable or e.get_current_event_state() in (Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK): return
        s = e.get_current_event_device().get_source()
        if s == Gdk.InputSource.TOUCHPAD: return
        if y == 0: return True
        self.do_zoom(y, f=1.3 if e.get_unit() == Gdk.ScrollUnit.WHEEL else False)
        return True

    def do_zoom(self, y, f=False):
        from math import log, exp
        f = f or 1.005
        zoom = self.animation.get_value_to() * exp(-y * log(f))
        zoom = min(max(zoom, self.zoom_level_best_fit()), 20)
        if self.mouse_target == None:
            self.mouse_target = self.widget_to_img_coord(self.mouse)
        self.animation.set_value_from(self.zoom)
        self.animation.set_value_to(zoom)
        self.animation.play()

    @staticmethod
    def paintable_size_changed(_, self): self.set_property("zoom", 0)

    @staticmethod
    def reset_mouse(e): setattr(e.get_widget(), "mouse", None)

    @staticmethod
    def reset_mouse_target(e): setattr(e.get_widget(), "mouse_target", None)

    @staticmethod
    def update_mouse(e, x, y): setattr(e.get_widget(), "mouse", (x, y))

    @staticmethod
    def adjustment_changed(self, b):
        self.get_property(b.name).connect("value-changed", queue_draw, self)
        self.configure_adjustments()

class MediaStream(Object, GObject.Object, Gdk.Paintable):
    uri = GObject.Property(type=str)
    paintable = GObject.Property(type=Gdk.Paintable)
    pipeline = GObject.Property(type=GObject.Object)
    event = GObject.Property(type=object)
    lock_until_done = GObject.Property(type=bool, default=True)
    loop = GObject.Property(type=bool, default=True)
    playing = GObject.Property(type=bool, default=True)
    has_video = GObject.Property(type=bool, default=False)
    has_audio = GObject.Property(type=bool, default=False)
    can_change_speed = GObject.Property(type=bool, default=False)
    volume = GObject.Property(type=float, minimum=0.0, default=0.0, maximum=1.0)
    speed = GObject.Property(type=float, minimum=-10.0, default=1.0, maximum=10.0)

    PAINTABLE_SINK = False

    @GObject.Property(type=GObject.GType.from_name("gint64"))
    def duration(self): return self._duration if self._duration > 1 else 0

    @duration.setter
    def duration(self, n):
        self._duration = n

    @GObject.Property(type=GObject.GType.from_name("gint64"))
    def position(self): return (self.paintable.get_property("timestamp") * 1e3) if isinstance(self.paintable, Gtk.MediaFile) else self._position

    @position.setter
    def position(self, timestamp):
        if isinstance(self.paintable, Gtk.MediaFile): self.paintable.seek(timestamp / 1e3 if timestamp else timestamp)
        elif timestamp >= 0: self.seek(timestamp, flags=Gst.SeekFlags.ACCURATE | Gst.SeekFlags.FLUSH)

    def __init__(self, data=None, stream=True, caps="", **kwargs):
        do_gst()
        self._position = self._duration = 0
        super().__init__(**kwargs)
        self.connect("notify::playing", self.__class__.playing_changed)
        self.connect("notify::volume", self.__class__.volume_changed)
        self.connect("notify::speed", self.__class__.speed_changed)
        playing = self.playing
        self.playing = False
        self.do_dispose()
        if not (data or self.uri): return
        s, s2, org = "", "", False
        if not data and self.uri:
            if self.uri.startswith("file://"):
                s = f"filesrc location=\"{uri_decode(self.uri)}\""
            else:
                s = f"urisourcebin uri=\"{self.uri}\""
            s2 = "! "
        else:
            org = data
            if isinstance(data, Gst.Buffer):
                org = None
            if isinstance(data, bytes):
                if stream and Gst.ElementFactory.find("giostreamsrc"):
                    data = Gio.MemoryInputStream.new_from_data(data)
                else:
                    s = "appsrc"
            if isinstance(data, GLib.Bytes):
                if stream and Gst.ElementFactory.find("giostreamsrc"):
                    data = Gio.MemoryInputStream.new_from_bytes(data)
                else:
                    data = Online.get_data(data)
                    s = "appsrc"
            if isinstance(data, Gio.InputStream):
                s = "giostreamsrc"
        try:
            if isinstance(data, Gst.Buffer) and caps and self.__class__.PAINTABLE_SINK:
                self.pipeline = Gst.parse_bin_from_description("appsrc emit-signals=false block=false name=Source" + (f" caps={caps}" if isinstance(caps, str) else ""))
                if not isinstance(caps, str): self.pipeline.get_by_name("Source").set_property("caps", caps)
            else:
                self.pipeline = Gst.parse_launch(f"{s} name=Source {s2}decodebin3 async_handling=false message_forward=false name=Decode ! fakesink sync=false qos=false name=Fake")
            if self.lock_until_done:
                self.event = Event()
            self.pipeline.set_bus(None)
            self.pipeline.set_properties(async_handling=False, message_forward=False)
            if isinstance(self.pipeline, Gst.Pipeline):
                self.pipeline.get_by_name("Decode").connect("select-stream", self.__class__.select_stream, self)
                if s.startswith("appsrc"): MediaStream.appsrc(self.pipeline.get_by_name("Source"), data)
                elif s == "giostreamsrc": self.pipeline.get_by_name("Source").set_property("stream", data)
                self.pipeline.get_by_name("Source").link(self.pipeline.get_by_name("Decode"))
                self.pipeline.set_state(Gst.State.PLAYING)
                self.pipeline.get_state(10 * Gst.SECOND)
                self.duration = self.pipeline.query_duration(Gst.Format.TIME)[-1]
                self.pipeline.set_state(Gst.State.PAUSED)
                self.pipeline.get_by_name("Fake").set_state(Gst.State.NULL)
                self.pipeline.remove(self.pipeline.get_by_name("Fake"))
            else:
                self.has_video = True
                self.set_paintable()
                self.pipeline.get_by_name("Source").link(self.pipeline.get_by_name("Paintable"))
                self.pipeline.set_state(Gst.State.PLAYING)
                self.pipeline.get_by_name("Source").emit("push-buffer", data)
                return
        except Exception as e: print("MediaStream:", e)
        if isinstance(self.pipeline, Gst.Pipeline):
            if self.duration:
                if not self.__class__.PAINTABLE_SINK and self.has_video:
                    self.playing = playing
                    self.media_file(org)
                    return
                else:
                    if self.has_video: self.add_video()
                    if self.has_audio: self.add_audio()
                    self.start_pipeline()
                    self.playing = playing
                    self.can_change_speed = True
            elif self.has_video:
                if s == "appsrc": self.pipeline.get_by_name("Source").set_state(Gst.State.READY)
                if self.__class__.PAINTABLE_SINK:
                    self.add_video()
                    self.start_pipeline()
            elif org:
                self.do_dispose()
                self.paintable = Gdk.Texture.new_from_bytes(org if isinstance(org, GLib.Bytes) else GLib.Bytes.new(org))
                self.has_video = True
                return
        if self.has_video and self.is_empty() and self.event and not self.event.is_set() and self.__class__.PAINTABLE_SINK: self.event.wait(timeout=10)
        if not self.duration and self.is_empty():
            if self.event and not self.event.is_set() and Log.mediastream: print("MediaStream timed out")
            try:
                paintable = None
                if isinstance(org, bytes):
                    org = GLib.Bytes.new(org)
                if isinstance(org, GLib.Bytes):
                    paintable = Gdk.Texture.new_from_bytes(org)
                    self.has_video = True
                else:
                    self.playing = playing
                    self.media_file(org)
                    return
            except:
                self.playing = playing
                self.media_file(org)
                return
            self.do_dispose()
            self.paintable = paintable
            self.emit("invalidate-size")
            self.emit("invalidate-contents")
        elif not self.duration and self.has_video: Task.invoke(self.finish, self.get_current_image())

    def is_empty(self):
        s = str(self.get_current_image())
        return "Empty" in s or "None" in s

    def media_file(self, org=None):
        self.do_dispose()
        if not (org or self.uri): return
        if self.lock_until_done:
            self.event = Event()
        if isinstance(org, bytes):
            org = Gio.MemoryInputStream.new_from_data(org)
        if isinstance(org, GLib.Bytes):
            org = Gio.MemoryInputStream.new_from_bytes(org)
        self.do_media_file(Gtk.MediaFile.new_for_input_stream(org) if isinstance(org, Gio.InputStream) else Gtk.MediaFile.new_for_file(Gio.File.new_for_uri(self.uri)))

    def do_media_file(self, paintable):
        for i in ("has-video", "has-audio"): paintable.bind_property(i, self, i, DEFAULT_BIND)
        paintable.bind_property("duration", self, "duration", DEFAULT_BIND, self.__class__.duration_bind)
        self.bind_property("volume", paintable, "volume", SYNC_BIND)
        self.paintable = paintable
        self.connects[self.paintable] = [self.paintable.connect("notify::timestamp", self.__class__.timestamp_changed, self), self.paintable.connect("invalidate-contents", self.__class__.paintable_invalidate_contents, self), self.paintable.connect("invalidate-size", self.__class__.paintable_invalidate_size, self)]
        paintable.pause()
        paintable.play()
        if self.event: self.event.wait(timeout=10)
        self.bind_property("playing", paintable, "playing", SYNC_BIND)

    @staticmethod
    def duration_bind(b, v): return v * 1e3

    @staticmethod
    def timestamp_changed(p, n, self):
        self.notify("position")
        self.try_loop()

    def try_loop(self):
        if self.loop and self.playing and self.duration > 1 and self.position > 1 and 0.1 > (self.duration - self.position) / 1e9:
            self.position = 0

    def finish(self, paintable):
        self.do_dispose()
        self.paintable = paintable
        self.emit("invalidate-size")
        self.emit("invalidate-contents")

    @staticmethod
    def destroy_pipeline(pipeline):
        if not pipeline: return
        try:
            global Gst
            from gi.repository import Gst
        except:
            Gst = False
        if not Gst: return
        if hasattr(pipeline, "set_state"): pipeline.set_state(Gst.State.NULL)
        if hasattr(pipeline, "video") and isinstance(pipeline.video, Gst.Element):
            del pipeline.video
        if hasattr(pipeline, "children"):
            for i in [i for i in pipeline.children]:
                if i.name == "Source":
                    if getattr(i.props, "stream", False):
                        stream = i.get_property("stream")
                        i.set_property("stream", None)
                        if stream: stream.close()
                    if hasattr(i, "current_offset"): del i.current_offset
                    if hasattr(i, "data"): del i.data
                i.set_state(Gst.State.NULL)
                pipeline.remove(i)
                i.do_dispose()
                i = None
        if hasattr(pipeline, "do_dispose"): pipeline.do_dispose()

    @staticmethod
    def appsrc(appsrc=None, data=None):
        if not appsrc:
            appsrc = Gst.ElementFactory.make("appsrc", "Source")
        if isinstance(data, Gst.Buffer):
            appsrc.data = data
            Task.invoke(appsrc.emit, "push-buffer", appsrc.data)
        else:
            appsrc.data = data if isinstance(data, bytes) else Online.get_data(data)
            appsrc.set_properties(stream_type=1, format=Gst.Format.BYTES, size=len(appsrc.data), block=True)
        appsrc.connect("need-data", MediaStream.on_need_data)
        appsrc.connect("seek-data", MediaStream.on_seek_data)
        return appsrc

    @staticmethod
    def on_need_data(appsrc, length):
        if not hasattr(appsrc, "data"): return
        if isinstance(appsrc.data, Gst.Buffer): return appsrc.emit("push-buffer", appsrc.data)
        offset = getattr(appsrc, "current_offset", 0)
        if offset >= appsrc.get_property("size"): return appsrc.emit("end-of-stream")
        chunk_size = min(length, appsrc.get_property("size") - offset)
        appsrc.current_offset = offset + chunk_size
        buffer = Gst.Buffer.new_wrapped(appsrc.data[offset : offset + chunk_size])
        appsrc.emit("push-buffer", buffer)

    @staticmethod
    def on_seek_data(appsrc, offset):
        if hasattr(appsrc, "data") and 0 <= offset <= appsrc.get_property("size"):
            appsrc.current_offset = offset
            return True
        return False

    def start_pipeline(self):
        self.pipeline.set_state(Gst.State.PAUSED)
        self.pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.ACCURATE | Gst.SeekFlags.FLUSH, 0)

    def add_audio(self):
        for t, n in (("audioconvert", "Audio"), ("volume", "Volume"), ("autoaudiosink", "AudioSink")): self.pipeline.add(Gst.ElementFactory.make(t, n))
        self.pipeline.get_by_name("Volume").set_property("volume", self.volume)
        self.pipeline.get_by_name("Volume").link(self.pipeline.get_by_name("AudioSink"))
        self.pipeline.get_by_name("Audio").link(self.pipeline.get_by_name("Volume"))
        if sys.platform == "linux": self.pipeline.get_by_name("Decode").link_pads("audio_0", self.pipeline.get_by_name("Audio"), "sink")
        else:
            for t, n in (("audioresample", "Resample"), ): self.pipeline.add(Gst.ElementFactory.make(t, n))
            self.pipeline.get_by_name("Resample").link(self.pipeline.get_by_name("Audio"))
            self.pipeline.get_by_name("Decode").link_pads("audio_0", self.pipeline.get_by_name("Resample"), "sink")
        if not self.has_video: self.pipeline.get_by_name("Audio").get_static_pad("sink").add_probe(Gst.PadProbeType.BUFFER, self.__class__.update_position, self)

    def add_video(self):
        self.set_paintable()
        self.pipeline.video = Gst.ElementFactory.make("videoconvert", "VideoConvert")
        self.pipeline.add(self.pipeline.video)
        self.pipeline.video.link(self.pipeline.get_by_name("Paintable"))
        if 1 > self.duration: self.pipeline.set_clock(None)
        if 1 > self.duration and len(getattr(self.pipeline.get_by_name("Decode"), "children", [])) >= 2 and hasattr(self.pipeline.get_by_name("Decode").children[1], "children"):
            d, p = self.pipeline.get_by_name("Decode").children[0].get_factory(), self.pipeline.get_by_name("Decode").children[1].children[0].get_factory()
            self.pipeline.get_by_name("Decode").set_state(Gst.State.NULL)
            self.pipeline.remove(self.pipeline.get_by_name("Decode"))
            self.pipeline.add(p.create("Decode"))
            self.pipeline.add(d.create("Parsed"))
            self.pipeline.get_by_name("Source").link(self.pipeline.get_by_name("Decode"))
            self.pipeline.get_by_name("Decode").link(self.pipeline.get_by_name("Parsed"))
            self.pipeline.get_by_name("Parsed").link(self.pipeline.video)
        else:
            if "video_0" in [i.name for i in self.pipeline.get_by_name("Decode").srcpads]: self.pipeline.get_by_name("Decode").link_pads("video_0", self.pipeline.video, "sink")
            else: self.pipeline.get_by_name("Decode").link(self.pipeline.video)

    def set_paintable(self, t=False):
        if Task.current() == Task.main():
            if not self.pipeline.get_by_name("Paintable"): self.pipeline.add(Gst.ElementFactory.make("gtk4paintablesink", "Paintable"))
            paintable = self.pipeline.get_by_name("Paintable")
            if paintable.find_property("reconfigure-on-window-resize"): paintable.set_property("reconfigure-on-window-resize", 0)
            paintable.set_property("qos", False)
            if 1 > self.duration:
                paintable.set_property("async", False)
                paintable.set_property("sync", False)
            self.paintable = paintable.get_property("paintable")
            self.connects[self.paintable] = [self.paintable.connect("invalidate-contents", self.__class__.paintable_invalidate_contents, self), self.paintable.connect("invalidate-size", self.__class__.paintable_invalidate_size, self), self.paintable.connect("notify::position", self.__class__.do_update_position, self)]
            if t: Task.invoke(t.set)
            return False
        t = Event()
        Task.invoke(self.set_paintable, t)
        t.wait(timeout=120)

    def do_dispose(self):
        self.paintable = None
        if self.event and not self.event.is_set(): self.event.set()
        if hasattr(self, "connects"):
            for i, v in self.connects.items():
                for it in v: i.disconnect(it)
        self.connects = {}
        if self.pipeline: self.__class__.destroy_pipeline(self.pipeline)
        self.event = self.task = self.pipeline = None
        GObject.Object.do_dispose(self)

    def seek(self, timestamp=0, flags=None):
        if not self.pipeline: return
        if timestamp != -1:
            timestamp = min(self.duration, max(0, timestamp))
            self._position = timestamp
            self.notify("position")
        if flags == None:
            flags = Gst.SeekFlags.FLUSH
        self.pipeline.seek(self.speed, Gst.Format.TIME, flags, Gst.SeekType.NONE if timestamp == -1 else Gst.SeekType.SET, timestamp, Gst.SeekType.NONE, -1)

    def play(self): setattr(self, "playing", True)
    def pause(self): setattr(self, "playing", False)
    def playpause(self): setattr(self, "playing", not self.playing)
    def backward(self):
        self.position = self.position - (2 * 1e9)
    def forward(self):
        self.position = self.position + (2 * 1e9)
    def page_backward(self):
        self.position = self.position - (10 * 1e9)
    def page_forward(self):
        self.position = self.position + (10 * 1e9)
    def volumeup(self): setattr(self, "volume", min(1.0, self.volume + 0.1))
    def volumedown(self): setattr(self, "volume", max(0.0, self.volume - 0.1))

    @staticmethod
    def select_stream(d, c, s, self):
        if s.get_stream_type() == Gst.StreamType.VIDEO and not self.has_video:
            self.has_video = True
            return 1
        if s.get_stream_type() == Gst.StreamType.AUDIO and not self.has_audio:
            self.has_audio = True
            return 1
        return 0

    @staticmethod
    def speed_changed(self, p):
        if not self.pipeline: return
        if self.speed == 0.0: return
        self.seek(-1, flags=Gst.SeekFlags.INSTANT_RATE_CHANGE)

    @staticmethod
    def volume_changed(self, p=None):
        if self.has_audio and self.pipeline and self.pipeline.get_by_name("Volume"): self.pipeline.get_by_name("Volume").set_property("volume", self.volume)

    @staticmethod
    def playing_changed(self, p):
        if not self.pipeline: return
        self.pipeline.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)

    def do_update_position(*args):
        if len(args) == 1:
            self = args[0]
        else:
            self = args[-1]
            self._position = args[0].get_timestamp()
        self.notify("position")
        self.try_loop()

    @staticmethod
    def update_position(pad, info, self):
        try:
            p, op = info.get_buffer().pts, self._position
            self._position = p
            if p != op: Task.invoke(self.do_update_position)
        except Exception as e: print("MediaStream:", e)
        return Gst.PadProbeReturn.OK

    @staticmethod
    def paintable_invalidate_contents(paintable, self):
        if self.is_empty(): return
        if self.event and not self.event.is_set():
            self.event.set()
            self.event = None
        if self.pipeline and hasattr(self.pipeline, "video"):
            self._position = self.pipeline.video.query_position(Gst.Format.TIME)[-1]
            self.do_update_position()
        self.emit("invalidate-contents")

    @staticmethod
    def paintable_invalidate_size(paintable, self):
        if self.is_empty(): return
        if self.event and not self.event.is_set():
            self.event.set()
            self.event = None
        self.emit("invalidate-size")

    def do_get_intrinsic_width(self): return self.paintable.get_intrinsic_width() if self.paintable else 0

    def do_get_intrinsic_height(self): return self.paintable.get_intrinsic_height() if self.paintable else 0

    def do_get_intrinsic_aspect_ratio(self): return self.paintable.get_intrinsic_aspect_ratio() if self.paintable else 0

    def do_get_flags(self): return 0

    def do_get_current_image(self): return self.paintable.get_current_image() if self.paintable else None

    def do_snapshot(self, s, w, h):
        if self.paintable: self.paintable.snapshot(s, w, h)

class LoopButton(Gtk.ToggleButton):
    def __init__(self, media=None, **kwargs):
        super().__init__(tooltip_text="Loop", icon_name="media-playlist-repeat", **kwargs)
        self.add_css_class(self.__class__.__name__.lower())
        self.add_css_class("flat")
        self.add_css_class("circular")
        self.bindings = []
        self.bind_media(media)

    def bind_media(self, media):
        for i in self.bindings: i.unbind()
        if media:
            self.bindings = [media.bind_property("loop", self, "active", SYNC_BIND)]

class VolumeButton(Object, Gtk.MenuButton):
    value = GObject.Property(type=float, minimum=0.0, default=0.5, maximum=1.0)
    def __init__(self, media=None, **kwargs):
        scale = Gtk.Scale(draw_value=True, digits=2, height_request=200, inverted=True, orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER)
        scale.set_format_value_func(self.__class__.format_func)
        for i in (0.25, 0.5, 0.75): scale.add_mark(i, Gtk.PositionType.TOP)
        scale.set_range(0.0, 1.0)
        super().__init__(tooltip_text="Volume", popover=Gtk.Popover(child=scale), **kwargs)
        self.add_css_class(self.__class__.__name__.lower())
        self.add_css_class("flat")
        self.add_css_class("circular")
        self.bindings = []
        self.bind_media(media)

    @staticmethod
    def format_func(scale, v): return f"{v * 100:.0f}%"

    def bind_media(self, media):
        for i in self.bindings: i.unbind()
        if media:
            self.bindings = [media.bind_property("volume", self, "value", SYNC_BIND), self.bind_property("value", self.get_popover().get_child().get_adjustment(), "value", SYNC_BIND),  self.get_popover().get_child().get_adjustment().bind_property("value", self, "icon-name", DEFAULT_BIND, self.__class__.icon_bind)]

    @staticmethod
    def icon_bind(b, v): return "audio-volume-muted-symbolic" if v == 0 else "audio-volume-high-symbolic" if v >= 0.6 else "audio-volume-medium-symbolic"

class SpeedButton(Gtk.MenuButton):
    def __init__(self, media=None, **kwargs):
        scale = Gtk.Scale(draw_value=True, digits=2, height_request=200, inverted=True, orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER)
        for i in (0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75): scale.add_mark(i, Gtk.PositionType.TOP)
        scale.set_range(-0.1, 2.0)
        super().__init__(tooltip_text="Speed", popover=Gtk.Popover(child=scale), **kwargs)
        self.add_css_class(self.__class__.__name__.lower())
        self.add_css_class("flat")
        self.add_css_class("circular")
        self.bindings = []
        self.bind_media(media)

    def bind_media(self, media):
        for i in self.bindings: i.unbind()
        if media:
            self.bindings = [media.bind_property("speed", self.get_popover().get_child().get_adjustment(), "value", SYNC_BIND), self.get_popover().get_child().get_adjustment().bind_property("value", self, "icon-name", DEFAULT_BIND, self.__class__.icon_bind)]
            if hasattr(media, "can_change_speed"): self.bindings.append(media.bind_property("can-change-speed", self, "sensitive", DEFAULT_BIND))

    @staticmethod
    def icon_bind(b, v): return "speedometer-medium-symbolic" if v == 1 else "speedometer-low-symbolic" if 1 > v else "speedometer-high-symbolic"

class MediaSeekbar(Gtk.Scale):
    def __init__(self, media=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, valign=Gtk.Align.CENTER, **kwargs)
        self.add_css_class(self.__class__.__name__.lower())
        self.connect("change-value", self.__class__.change_value)
        self.bindings = []
        self.bind_media(media)
        self.get_adjustment().connect("notify::value", self.__class__.tooltip_bind, self)

    def bind_media(self, media):
        for i in self.bindings: i.unbind()
        if media:
            self.bindings = [media.bind_property("duration", self.get_adjustment(), "upper", DEFAULT_BIND), media.bind_property("position", self.get_adjustment(), "value", DEFAULT_BIND)]

    @staticmethod
    def change_value(self, t, v):
        media = self.bindings[0].get_property("source")
        if t == Gtk.ScrollType.STEP_BACKWARD: media.backward()
        elif t == Gtk.ScrollType.STEP_FORWARD: media.forward()
        elif t == Gtk.ScrollType.PAGE_BACKWARD: media.page_backward()
        elif t == Gtk.ScrollType.PAGE_FORWARD: media.page_forward()
        else:
            media.position = v
        return True

    @staticmethod
    def tooltip_bind(a, p, self):
        if not self.get_mapped(): return
        v = f"{format_time(int(a.get_value()))} / {format_time(int(a.get_upper()))}"
        if self.get_tooltip_text() != v: self.set_tooltip_text(v)

class PlaybackButton(Gtk.Button):
    def __init__(self, media=None, **kwargs):
        if not "tooltip_text" in kwargs:
            kwargs["tooltip_text"] = "Pause" if media and media.playing else "Play"
        super().__init__(**kwargs)
        self.add_css_class(self.__class__.__name__.lower())
        self.add_css_class("flat")
        self.add_css_class("circular")
        self.connect("clicked", self.__class__.callback)
        self.bindings = []
        self.bind_media(media)

    def bind_media(self, media):
        for i in self.bindings: i.unbind()
        if media:
            self.set_tooltip_text(self.__class__.playing_bind2(None, media.playing))
            self.bindings = [self.bind_property("tooltip-text", media, "playing", SYNC_BIND, self.__class__.playing_bind, self.__class__.playing_bind2), self.bind_property("tooltip-text", self, "icon-name", DEFAULT_BIND, self.__class__.icon_bind)]

    @staticmethod
    def callback(b): b.set_tooltip_text("Pause" if b.get_tooltip_text() == "Play" else "Play")

    @staticmethod
    def icon_bind(b, v): return "media-playback-pause-symbolic" if v == "Pause" else "media-playback-start-symbolic"

    @staticmethod
    def playing_bind(b, v): return v == "Pause"

    @staticmethod
    def playing_bind2(b, v): return "Pause" if v else "Play"

class MediaControls(Object, Gtk.Box):
    loop_button = GObject.Property(type=LoopButton)
    volume_button = GObject.Property(type=VolumeButton)
    playback_button = GObject.Property(type=PlaybackButton)
    speed_button = GObject.Property(type=SpeedButton)
    seekbar = GObject.Property(type=MediaSeekbar)
    media_stream = GObject.Property(type=Gdk.Paintable)

    shortcuts = {
        "Volume Up": "w",
        "Volume Down": "s",
        "Backward": "a",
        "Forward": "d",
        "Play/Pause": "space"
    }

    def __init__(self, **kwargs):
        super().__init__(css_name="media-controls", focusable=True, **kwargs)
        e = Gtk.EventControllerKey()
        e.connect("key-pressed", self.__class__.on_key_pressed)
        self.add_controller(e)
        self.media_bindings = []
        self.loop_button, self.volume_button, self.playback_button, self.speed_button, self.seekbar = LoopButton(), VolumeButton(), PlaybackButton(), SpeedButton(), MediaSeekbar(hexpand=True)
        for i in (self.volume_button, self.playback_button, self.speed_button, self.seekbar, self.loop_button):
            i.connect("notify::visible", self.__class__.child_visible_changed)
            self.append(i)
        self.bindings = [self.seekbar.bind_property("visible", self.loop_button, "visible", DEFAULT_BIND), self.seekbar.bind_property("visible", self.speed_button, "visible", DEFAULT_BIND, self.__class__.speed_bind), self.seekbar.bind_property("visible", self.playback_button, "visible", DEFAULT_BIND)]
        if self.media_stream: self.__class__.bind_media(self, self.media_stream)
        self.connect("notify::media-stream", self.__class__.bind_media)

    @staticmethod
    def speed_bind(b, v):
        stream = b.get_property("source").get_ancestor(MediaControls).media_stream
        return v and stream and stream.__class__.find_property("speed") and getattr(stream, "can_change_speed", True)

    @staticmethod
    def on_key_pressed(e, v, kc, s):
        self = e.get_widget()
        if not self.media_stream: return
        if v == Gdk.KEY_space: self.media_stream.playpause()
        if v in (Gdk.KEY_a, Gdk.KEY_d): self.media_stream.backward() if v == Gdk.KEY_a else self.media_stream.forward()
        if v in (Gdk.KEY_w, Gdk.KEY_s): self.media_stream.volumeup() if v == Gdk.KEY_w else self.media_stream.volumedown()

    @staticmethod
    def child_visible_changed(child, param=None):
        self = child.get_ancestor(MediaControls)
        if not self: return
        self.set_visible(any(i.get_visible() for i in self))

    @staticmethod
    def bind_media(self, p=None):
        self.seekbar.set_visible(False)
        for i in self.media_bindings: i.unbind()
        for i in (self.loop_button, self.volume_button, self.playback_button, self.speed_button, self.seekbar): i.bind_media(self.media_stream)
        if self.media_stream:
            self.media_bindings = [self.media_stream.bind_property("has-audio", self.volume_button, "visible", DEFAULT_BIND), self.media_stream.bind_property("duration", self.seekbar, "visible", DEFAULT_BIND, self.__class__.duration_bind)]
        else:
            self.media_bindings = []

    @staticmethod
    def duration_bind(b, v): return v > 0

class Avatar(Bin):
    custom_image = GObject.Property(type=Gdk.Paintable)
    icon_name = GObject.Property(type=str)
    show_initials = GObject.Property(type=bool, default=True)
    size = GObject.Property(type=int, default=-1)
    text = GObject.Property(type=str)
    spinner = GObject.Property(type=bool, default=False)
    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", self.__class__.__name__.lower())
        kwargs.setdefault("overflow", Gtk.Overflow.HIDDEN)
        super().__init__(**kwargs)
        self.label = Gtk.Label()
        self.image = Gtk.Image()
        self.bind_property("text", self.label, "label", DEFAULT_BIND, self.__class__.label_bind)
        self.bind_property("size", self.label, "attributes", DEFAULT_BIND, self.__class__.attr_bind)
        self.bind_property("size", self.image, "pixel-size", DEFAULT_BIND)
        self.bind_property("size", self, "height-request", DEFAULT_BIND)
        self.bind_property("size", self, "width-request", DEFAULT_BIND)
        for i in ("spinner", "custom-image", "icon-name", "show-initials", "text"): self.connect(f"notify::{i}", self.__class__.do)
        self.do()

    def do(self, *_):
        if getattr(self, "changing", False): return
        n = ((str_hash(self.text) % 14 ) + 1) if self.text else 1
        self.set_css_classes([i for i in self.get_css_classes() if not i.startswith("color")] + [f"color{n}"])
        if self.spinner:
            self.image.set_from_icon_name(Spinner.icon)
            self.image.add_css_class("spinner")
            self.set_child(self.image)
            return
        else: self.image.remove_css_class("spinner")
        if self.custom_image:
            source = self.custom_image
            width = source.get_intrinsic_width()
            height = source.get_intrinsic_height()
            size = self.size * self.get_scale_factor()
            if width > height:
                scaled_height = float(size)
                scaled_width = float(width) * scaled_height / float(height)
            elif width < height:
                scaled_width = float(size)
                scaled_height = float(height) * scaled_width / float(width)
            else:
                scaled_width = scaled_height = float(size)
            snapshot = Gtk.Snapshot.new()
            snapshot.translate(Graphene.Point().init((size - scaled_width) / 2.0, (size - scaled_height) / 2.0))
            if isinstance(source, Gdk.Texture):
                filter_mode = Gsk.ScalingFilter.NEAREST if scaled_width > width or scaled_height > height else Gsk.ScalingFilter.TRILINEAR
                snapshot.append_scaled_texture(source, filter_mode, Graphene.Rect().init(0, 0, scaled_width, scaled_height))
            else:source.snapshot(snapshot, scaled_width, scaled_height)
            paintable = snapshot.to_paintable(Graphene.Size().init(size, size))
            self.image.set_from_paintable(paintable)
            self.set_child(self.image)
        elif self.show_initials and self.text: self.set_child(self.label)
        else:
            self.image.set_from_icon_name(self.icon_name if self.icon_name else "folder-user-symbolic")
            self.set_child(self.image)

    @staticmethod
    def label_bind(b, v): return extract_initials_from_text(v) if v else ""

    @staticmethod
    def attr_bind(b, v):
        attrs = Pango.AttrList.new()
        attr = Pango.attr_size_new_absolute(round(v * 300))
        attrs.insert(attr)
        return attrs

class Media(Object, Gtk.Overlay):
    avatar = GObject.Property(type=Avatar)
    picture = GObject.Property(type=Gtk.Widget)
    controls = GObject.Property(type=MediaControls)
    scrolled_window = GObject.Property(type=ScrolledWindow)
    media_stream = GObject.Property(type=Gdk.Paintable)

    def __init__(self, zoom=False, avatar=False, controls=True, **kwargs):
        if "paintable" in kwargs:
            kwargs["media_stream"] = kwargs["paintable"]
            del kwargs["paintable"]
        kwargs.setdefault("css_name", self.__class__.__name__.lower())
        super().__init__(child=Gtk.GraphicsOffload(), **kwargs)
        self.should_controls = controls
        if avatar:
            self.avatar = Avatar() if type(avatar) == bool else avatar
        elif zoom:
            self.picture = Picture()
            self.scrolled_window = ScrolledWindow(child=self.picture)
        else:
            self.picture = Gtk.Picture()
        self.connect("notify::media-stream", self.__class__.update_child)
        self.update_child(first=True)
        Window.controller_init(self)

    def get_paintable(self): return self.media_stream
    def set_paintable(self, v): setattr(self, "media_stream", v)

    @staticmethod
    def on_scroll(e, x, y):
        self = e.get_widget()
        if not isinstance(self.picture, Picture) and isinstance(self.media_stream, MediaStream) and self.media_stream.has_audio and self.media_stream.has_video:
            self.media_stream.volume = float(max(0.0, min(self.media_stream.volume + -y * 0.02, 1.0)))
            return True

    def do_dispose(self):
        if hasattr(self.media_stream, "pause"): Task.invoke(self.media_stream.pause)
        Task.invoke(self.set_child, None)
        for i in ("media_stream", "scrolled_window", "controls", "picture"): Task.invoke(setattr, self, i, None)

    def do_grab_focus(self):
        if self.controls: Task.invoke(self.controls.grab_focus)
        elif self.picture: Task.invoke(self.picture.grab_focus)
        elif self.avatar: Task.invoke(self.avatar.grab_focus)

    @staticmethod
    def set_tooltip(l, p=None):
        s = []
        for i in (l.get_value(), l.get_adjustment().get_upper()):
            i = int(i)
            hours = i // 3600
            minutes = (i % 3600) // 60
            seconds = i % 60
            s.append(f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}")
        Task.invoke(l.set_tooltip_text, " / ".join(s))

    def update_child(self, *_, first=False):
        off = self.get_child()
        if not off: return
        if self.media_stream:
            if self.avatar:
                self.avatar.spinner = False
        else:
            if self.avatar:
                self.avatar.set_property("custom-image", self.media_stream)
                off.set_child(self.avatar)
            else: off.set_child(Spinner())
            return
        off.set_child(None)
        child = self.avatar if self.avatar else self.scrolled_window if self.scrolled_window else self.picture
        if self.should_controls and self.media_stream.find_property("duration") and self.media_stream.get_property("duration") > 1 and not self.controls:
            self.controls = MediaControls(hexpand=True)
        if self.should_controls and self.controls:
            self.controls.unparent()
            if self.controls.media_stream: self.controls.media_stream.pause()
            self.controls.media_stream = self.media_stream
        if (isinstance(self.media_stream, MediaStream) and self.media_stream.paintable) or self.media_stream and not isinstance(self.media_stream, MediaStream):
            if self.avatar: self.avatar.set_property("custom-image", self.media_stream)
            elif self.picture: self.picture.set_property("paintable", self.media_stream)
            if self.should_controls and self.controls:
                self.controls.set_properties(valign=Gtk.Align.END, vexpand=True)
                self.controls.add_css_class("dark-blur-background")
                self.add_overlay(self.controls)
            off.set_child(child)
        elif self.should_controls and self.controls:
            self.controls.set_properties(valign=Gtk.Align.CENTER, vexpand=False)
            self.controls.remove_css_class("dark-blur-background")
            off.set_child(self.controls)

class NavigationButton(Object, Gtk.Button):
    popover_menu = GObject.Property(type=Gtk.PopoverMenu)
    def __init__(self, setup_menu=None, callback=None, **kwargs):
        super().__init__(sensitive=False, **kwargs)
        self.popover_menu = Gtk.PopoverMenu()
        self.popover_menu.connect("closed", self.__class__.menu_closed)
        self.popover_menu.set_parent(self)
        self.setup_menu = setup_menu
        if callback: self.connect("clicked", callback)
        e = Gtk.GestureLongPress(button=1)
        e.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        e.set_propagation_limit(Gtk.PropagationLimit.NONE)
        e.connect("pressed", self.__class__.click_hold, "pressed")
        self.add_controller(e)

    @staticmethod
    def click_hold(e, *_):
        self = e.get_widget()
        if not self.setup_menu or not self.get_sensitive(): return
        self.popover_menu.set_menu_model(self.setup_menu(self))
        self.popover_menu.popup()
        return True

    @staticmethod
    def menu_closed(m): Task.invoke(m.set_menu_model, None)

class NextButton(NavigationButton):
    def __init__(self, setup_menu=None, callback=None, **kwargs):
        super().__init__(tooltip_text="Next", icon_name="go-next-symbolic", setup_menu=setup_menu, callback=callback, **kwargs)

class PreviousButton(NavigationButton):
    def __init__(self, setup_menu=None, callback=None, **kwargs):
        super().__init__(tooltip_text="Previous", icon_name="go-previous-symbolic", setup_menu=setup_menu, callback=callback, **kwargs)

class CSS(Object, Gtk.CssProvider):
    @GObject.Property(type=str)
    def css(self): return self._css

    @css.setter
    def css(self, value):
        if hasattr(self.__class__, "remove_backdrop"):
            value = self.__class__.remove_backdrop.sub("", value).replace("backdrop-filter", "")
        self._css = value.replace("    ", "")
        self.load_from_string(self._css)

    def __init__(self, css="", priority=Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION):
        self._css = ""
        super().__init__()
        if not hasattr(self.__class__, "remove_backdrop"):
            if 21 >= Gtk.get_minor_version():
                from re import compile as Regex
                self.__class__.remove_backdrop = Regex(r"backdrop-filter:.*;")
        self.css = css
        try: Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self, priority)
        except Exception as e: print("CSS:", e)
        try: Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", self, "prefers-color-scheme", DEFAULT_BIND)
        except Exception as e: print("CSS:", e)

    def dark_bind(b, v): Gtk.InterfaceColorScheme.DARK if v else Gtk.InterfaceColorScheme.LIGHT

    def color_scheme_bind(b, v):
        if isinstance(v, Gtk.InterfaceColorScheme): return 4 if v == Gtk.InterfaceColorScheme.DARK else 1
        else: return Gtk.InterfaceColorScheme.DARK if "DARK" in v.name else Gtk.InterfaceColorScheme.LIGHT

class App(Object, Gtk.Application):
    @classproperty
    def default(cls, *_): return cls.get_default()

    data = GObject.Property(type=Data)
    data_folder = GObject.Property(type=Gio.File)
    default_menu = GObject.Property(type=Gio.Menu)
    shortcuts = GObject.Property(type=ShortcutsDialog)
    about = GObject.Property(type=AboutDialog)
    color_css = GObject.Property(type=str)
    css = GObject.Property(type=str)
    utils_css = GObject.Property(type=str)

    def __init__(self, shortcuts=None, data=None, activate=None, shutdown=None, file_open=None, command_line=None, info=None, actions=(), about=True, window_removed=None, install=True, log=True, data_folder=False, theme=Gtk.InterfaceColorScheme.DEFAULT, **kwargs):
        shortcuts = shortcuts or {}
        if kwargs.get("flags", None) == None and "flags" in kwargs:
            del kwargs["flags"]
        if file_open and not "flags" in kwargs:
            kwargs["flags"] = Gio.ApplicationFlags.HANDLES_OPEN
        if command_line and not "flags" in kwargs:
            kwargs["flags"] = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        if info: App.default_info(info)
        super().__init__(application_id=(info["ID"] if info else "") or "org.example.Example", **kwargs)
        self.set_default()
        if install and ARGS[-1] == "--install":
            Install.info = info
            if FLATPAK_ID:
                global SYSTEM_DATA
                SYSTEM_DATA = [SYSTEM_DATA[0]]
                Install.bin_location = Path("app", Install.bin_location)
                global PACKAGE_LOCATION
                PACKAGE_LOCATION = Path("app", PACKAGE_LOCATION)
            Install()
            sys.exit()
        if Gio.ApplicationFlags.NON_UNIQUE in self.get_flags():
            App.default = self
        else:
            self.register()
            if self.get_is_remote():
                self.run(ARGS)
                sys.exit()
        if FLATPAK_ID: Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(Path(SYSTEM_DATA[0], self.get_application_id()))
        if hasattr(sys, "_MEIPASS"): Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(Path(sys._MEIPASS, "assets"))
        self.utils_css = self.__class__.UTILS_CSS + "\n"
        self.bind_property("css", CSS(priority=Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1), "css", SYNC_BIND)
        for i in ("utils-css", "color-css"): self.bind_property(i, CSS(), "css", SYNC_BIND)
        self.data_folder = data_folder or Gio.File.new_for_path(DATA)
        self.add_actions(*actions)
        if info:
            if not FLATPAK_ID:
                flatpak_data = Path(HOME, ".var", "app", self.get_application_id(), "data")
                self.data_folder = Gio.File.new_for_path(flatpak_data) if exists(flatpak_data) else self.data_folder.get_child(info["Name"])
            if about: self.add_actions(("about", self.__class__.default_show_about))
            if shortcuts: self.add_actions(("shortcuts", self.__class__.default_show_shortcuts, "<primary>question"))
            if about:
                self.about = AboutDialog(application_name=info["Name"], issue_url=info["Issue URL"], website=info["Website"], application_icon=info["ID"], license_type=info["License"], developer_name=info["Developer"], version=info["Version"], release_notes=info["Release Notes"][-1][-1])
            if shortcuts:
                self.shortcuts = ShortcutsDialog(shortcuts)
            if about and shortcuts:
                self.default_menu = Menu({"Keyboard Shortcuts": "shortcuts", f"About {self.about.get_application_name()}": "about"})
            elif about:
                self.default_menu = Menu({f"About {self.about.get_application_name()}": "about"})
        if data:
            if type(data) == tuple and any(issubclass(i, DataWindow) for i in data) and not window_removed:
                window_removed = self.__class__.persist_windows_window_removed
            shutdown = shutdown or self.__class__.default_data_shutdown
            p = Path(self.__class__.default.data_folder, "data")
            if GLib.getenv("NO_BACKUP") != "1" and exists(p):
                now = GLib.DateTime.new_now_utc()
                copy(p, p + f" {now.format('%Y%m%d%H%M%S')}")
                files = sorted((i for i in list_dir(self.__class__.default.data_folder) if i.startswith("data ") and i.split("data ", 1)[-1].isdigit() and len(i.split("data ", 1)[-1]) == 14), key=alphabetical_sort)
                while len(files) > 3: delete(Path(self.__class__.default.data_folder, files.pop(0)))
            self.__class__.default.data = Data(p, data)
        if activate: self.connect("activate", activate)
        if shutdown: self.connect("shutdown", shutdown)
        if file_open: self.connect("open", file_open)
        if command_line: self.connect("command-line", command_line)
        if window_removed: self.connect("window-removed", window_removed)
        if log and GLib.getenv("NO_LOG") != "1":
            self.add_actions(("log", self.__class__.log, "F8"))
            Task.invoke(Log, log=False)
        try:
            if GLib.getenv("NO_ADW"): raise
            from gi.repository.Adw import init, StyleManager
            init()
            style_manager = StyleManager.get_default()
        except:
            style_manager = None
        try:
            if "no-portals" in (GLib.getenv("GDK_DEBUG") or "") or theme != Gtk.InterfaceColorScheme.DEFAULT:
                Gtk.Settings.get_default().set_property("gtk-interface-color-scheme", theme)
                if style_manager: Gtk.Settings.get_default().bind_property("gtk-interface-color-scheme", style_manager, "color-scheme", SYNC_BIND, CSS.color_scheme_bind, CSS.color_scheme_bind)
            elif theme == Gtk.InterfaceColorScheme.DEFAULT and style_manager: style_manager.bind_property("dark", Gtk.Settings.get_default(), "gtk-interface-color-scheme", DEFAULT_BIND, CSS.dark_bind)
        except Exception as e:
            print("App:", e)

    @staticmethod
    def log(*_):
        if Log.instance: Log.instance.present()

    @staticmethod
    def quit_default(*args):
        if App.default: App.default.quit()

    @staticmethod
    def persist_windows_window_removed(a, w):
        wi = DataWindow.get_all()
        if not wi or not isinstance(w, DataWindow): return
        App.default.data.delete(table="Windows", conditions="ID = ?", conds=(w.get_id(),))

    def add_actions(self, *actions):
        for i in actions:
            name, callback, accels = i[0], i[1], i[2] if len(i) == 3 else ""
            self.add_action(Gio.SimpleAction.new(name, None))
            if accels != "": self.set_accels_for_action(f"app.{name}", accels.split(" "))
            if callback: self.lookup_action(name).connect("activate", callback)

    @staticmethod
    def default_info(info):
        for k, v in {
            "ID": "org.example.Example",
            "Description": "<p>No description</p>",
            "Developer": "Example",
            "Version": "1.0",
            "Comment": "No comment",
            "Keywords": [],
            "Categories": [],
            "Ratings": [],
            "MimeTypes": [],
            "Screenshots": [],
            "Release Notes": [("1.0", GLib.DateTime.new_now_local().format("%Y-%m-%d"), "<ul><li>First release</li></ul>")],
            "Supports": {"control": ["pointing", "keyboard", "touch"]},
            "Issue URL": "https://example.org/issues",
            "Website": "https://example.org/example",
            "License": Gtk.License.MIT_X11,
        }.items(): info.setdefault(k, v)
        info.setdefault("Name", info["ID"].rsplit(".", 1)[-1])
        info.setdefault("Binary", info["Name"].lower())
        info.setdefault("Branding", ["#000000", "#ffffff"])

    @staticmethod
    def default_show_about(*_): App.default.about.present()

    @staticmethod
    def default_show_shortcuts(*_): App.default.shortcuts.present()

    @staticmethod
    def default_data_shutdown(a): a.data.close()

    def main(self=None, css=""):
        self = self or App.default
        if not self: return "No App"
        if css:
            if not self.css:
                self.css = ""
            self.css += css
        self.run(ARGS)

App.UTILS_CSS = ""

class Menu(Gio.Menu):
    def __init__(self, *args):
        super().__init__()
        self.parse(*args)

    def parse(self=None, d=None):
        if isinstance(self, dict):
            d = self
            self = None
        d = d or {}
        self = self or Gio.Menu.new()
        for k, v in d.items():
            if isinstance(v, str):
                if v.startswith("custom::"):
                    it = Gio.MenuItem.new(k, k.lower().replace(" ", "-"))
                    it.set_attribute_value("custom", get_variant(v.split("custom::", 1)[-1]))
                    self.append_item(it)
                else:
                    self.append(k, v if "." in v else f"app.{v}")
            elif isinstance(v, dict): self.append_submenu(k if not k.startswith("!") else None, Menu(v))
            elif isinstance(v, Gio.Menu): self.append_section(k if not k.startswith("!") else None, v)
        return self

class PaintableTask(Object, GObject.Object):
    headers = GObject.Property(type=object)
    func = GObject.Property(type=object)
    data = GObject.Property(type=object)
    uri = GObject.Property(type=str)
    error = GObject.Property(type=object)
    media_stream_args = GObject.Property(type=object)

    def __init__(self, func=None, data=None, uri="", error=None, start=True, media_stream_args=None, headers=None):
        super().__init__()
        do_gst()
        self.headers = headers or {}
        self.media_stream_args = media_stream_args or {}
        self.func = func
        self.data = data
        if isinstance(uri, Gio.File):
            uri = uri.get_path() if uri.get_uri().startswith("file://") else uri.get_uri()
        self.uri = uri
        self.error = error or self.__class__.handle_load_error
        if start: self.start()

    def start(self):
        if not self.uri: return
        try:
            if self.uri.startswith("archive://") and f"|{SEPARATOR}" in self.uri:
                Task(self.__class__.get_zip_bytes, self).start()
                return
            if not "://" in self.uri:
                self.uri = uri_relative_encode(self.uri)
            mimetype = Gio.content_type_guess(self.uri)[0] if self.uri else None
            if self.uri.startswith("file://") and mimetype.endswith("zip"): Task(self.__class__.get_zip_bytes, self).start()
            else: Task(self.__class__.get_data, self).start()
        except Exception as e: print(self.uri, e)

    @staticmethod
    def handle_load_error(*args):
        if len(args) >= 6:
            data, uri, _async, user_data, media_stream_args, error = args
            if is_online(uri) and isinstance(data, bytes):
                try:
                    h = data.decode()
                    if not "<!DOCTYPE html>" in h:
                        h = ""
                except:
                    h = ""
                Task.invoke(Online.Intervention, uri, h)
            else: print("PaintableTask:", uri, error)
        else: print("PaintableTask:", args)

    def get_zip_bytes(self):
        if not self.uri: return
        from zipfile import ZipFile
        if self.uri.startswith("archive://"):
            zz, i = self.uri.split("|" + SEPARATOR, 1)
            z = zipfile.ZipFile(zz.split("archive://", 1)[-1], "r")
        else:
            z = zipfile.ZipFile(self.uri, "r")
            i = sorted((i for i in z.namelist() if Gio.content_type_guess(i)[0].startswith(("image", "video"))), key=alphabetical_sort)[0]
        self.data_to_paintable(GLib.Bytes.new(z.read(i)), uri=self.uri, _async=self.func, user_data=self.data, error=self.error, media_stream_args=self.media_stream_args)

    def get_data(self):
        try:
            if self.uri.startswith("file://"):
                data = None
            else:
                data = Online.Request(self.uri, headers=self.headers)
        except Exception as e: return Task.invoke(self.error, *(self.data, self.uri, None, None, self.media_stream_args, e)) if self.error else print("PaintableTask:", self.uri, e)
        p = self.data_to_paintable(data, self.uri, error=self.error, media_stream_args=self.media_stream_args)
        if self.func and p and self.data: self.func(p, self.data)
        elif self.func and p: self.func(p)
        if hasattr(self.data, "task") and self.data.task == self:
            self.data.task = None
        self.func = None
        self.data = None
        self.uri = None
        self.error = None
        self.run_dispose()

    @staticmethod
    def data_to_paintable(data, uri="", _async=None, user_data=None, error=None, media_stream_args=None):
        media_stream_args = media_stream_args or {}
        try:
            if uri.startswith("file://") and uri.endswith(".svg"):
                t = Gtk.IconPaintable.new_for_file(Gio.File.new_for_uri(uri), 1, 1)
                t.uri = uri
                if _async: _async(t, user_data)
                else: return t
                return
            t = MediaStream(data, uri=uri, stream=not ".mp3" in uri, **media_stream_args)
            event = Event()
            Task.invoke(event.set)
            event.wait()
            if _async: _async(t, user_data)
            else: return t
        except Exception as e:
            if error:
                if Log.paintabletask: print("data_to_paintable error", e)
                Task.invoke(error, *(data, uri, _async, user_data, media_stream_args, e))

class Paintable:
    @staticmethod
    def to_pixels(paintable=None, size=False):
        if not size and isinstance(paintable, Gdk.Texture):
            width, height = paintable.get_intrinsic_width(), paintable.get_intrinsic_height()
            data = Paintable.download_texture(paintable)
        else:
            paintable = Paintable.get(paintable)
            if not paintable or MediaStream.is_empty(paintable): return []
            width, height = paintable.get_intrinsic_width(), paintable.get_intrinsic_height()
            if size:
                width, height = clamp_size(size, width, height)
            node = Paintable.resize(paintable, w=width if size else 0, h=height if size else 0, node=True)
            if node:
                data = Paintable.download_texture(Paintable.render_texture(node))
            else:
                print("Could not get the node from", paintable)
                return []
        return RGBAPixels(data, width, height)

    @staticmethod
    def crop(paintable, x=0, y=0, w=0, h=0, node=False):
        if w == 0 and h == 0:
            if node:
                snapshot = Gtk.Snapshot.new()
                paintable.snapshot(snapshot, paintable.get_intrinsic_width(), paintable.get_intrinsic_height())
                return snapshot.to_node()
            return paintable
        snapshot = Gtk.Snapshot.new()
        paintable.snapshot(snapshot, paintable.get_intrinsic_width(), paintable.get_intrinsic_height())
        cropped = Gtk.Snapshot.new()
        r = Graphene.Rect()
        Graphene.Rect.init(r, 0, 0, max(w, 1), max(h, 1))
        cropped.push_clip(r)
        p = Graphene.Point()
        Graphene.Point.init(p, -x, -y)
        cropped.translate(p)
        cropped.append_node(snapshot.to_node())
        cropped.pop()
        if node: return cropped.to_node()
        return cropped.to_paintable()

    @staticmethod
    def resize(paintable, w=0, h=0, node=False):
        if w == 0 and h == 0:
            if node:
                snapshot = Gtk.Snapshot.new()
                paintable.snapshot(snapshot, paintable.get_intrinsic_width(), paintable.get_intrinsic_height())
                return snapshot.to_node()
            return paintable
        snapshot = Gtk.Snapshot.new()
        paintable.snapshot(snapshot, w, h)
        if node: return snapshot.to_node()
        return snapshot.to_paintable()

    @staticmethod
    def do_renderer():
        if hasattr(Paintable, "renderer"): return
        Paintable.renderer = Gsk.CairoRenderer.new()
        Paintable.renderer.realize_for_display(Gdk.Display.get_default())
        global pythonapi, gtk, c_ubyte
        from ctypes import POINTER, CDLL, pythonapi, util, c_void_p, py_object, c_size_t, c_ubyte
        pythonapi.PyCapsule_GetPointer.restype = c_void_p
        pythonapi.PyCapsule_GetPointer.argtypes = [py_object]
        try:
            gtk
        except:
            gtk = CDLL(util.find_library("gtk-4") or "libgtk-4-1.dll")
        gtk.gdk_texture_download.argtypes = [c_void_p, POINTER(c_ubyte), c_size_t]
        gtk.gdk_texture_download.restype = None

    @staticmethod
    def render_texture(node):
        Paintable.do_renderer()
        return Paintable.renderer.render_texture(node)

    @staticmethod
    def download_texture(texture):
        stride = texture.get_width() * 4
        buffer = (c_ubyte * (stride * texture.get_height()))()
        gtk.gdk_texture_download(pythonapi.PyCapsule_GetPointer(texture.__gpointer__, None), buffer, stride)
        return buffer

    @staticmethod
    def get(value):
        if hasattr(value, "get_custom_image"):
            value = value.get_custom_image()
        if hasattr(value, "get_media_stream"):
            value = value.get_media_stream()
        if hasattr(value, "get_paintable"):
            value = value.get_paintable()
        if hasattr(value, "get_static_image"):
            value = value.get_static_image() or value
        if hasattr(value, "get_current_image"):
            value = value.get_current_image() or value
        return value

    @staticmethod
    def to_value(v):
        v = Paintable.get(v)
        if v:
            v = Paintable.to_texture(v)
        if v: return Gdk.ContentProvider.new_for_bytes("image/png", v.save_to_png_bytes())

    @staticmethod
    def to_texture(v):
        snapshot = Gtk.Snapshot.new()
        v.snapshot(snapshot, v.get_intrinsic_width(), v.get_intrinsic_height())
        v = snapshot.to_node()
        v = Paintable.render_texture(v)
        return v

class RGBAPixels:
    def __init__(self, data, width, height):
        self.data = data
        self.width = width
        self.height = height

    def __getitem__(self, index):
        if isinstance(index, tuple):
            x, y = index
            index = y * self.width + x

        i = index * 4
        return self.data[i+2], self.data[i+1], self.data[i], self.data[i+3]

    def __len__(self): return self.width * self.height

class Palette:
    @staticmethod
    def set_colors(arg=None):
        App.default.color_css = (":root { " + " ".join(tuple(fr"--color-{n + 1}: rgb{c};" for n, c in enumerate(arg.colors))) + " }") if arg and hasattr(arg, "colors") and arg.colors else ""
        for w in App.default.get_windows():
            if App.default.color_css:
                if not "colored" in w.get_css_classes(): w.add_css_class("colored")
            elif "colored" in w.get_css_classes(): w.remove_css_class("colored")

    @staticmethod
    def from_paintable(value, size=64, colors=3, duration=10, minimum_light=10, maximum_light=60, minimum_saturation=50, distance=40):
        if hasattr(value, "colors") and isinstance(value.colors, list) and len(value.colors) == colors: return value.colors
        start = GLib.get_monotonic_time() if duration else 0
        try:
            pixel_colors = Paintable.to_pixels(paintable=value, size=size)
        except Exception as e:
            print("Palette:", e)
            return []
        if colors > len(pixel_colors):
            print("Palette:", "Not enough pixels")
            return []
        else: return Palette.from_pixels(pixel_colors, colors=colors, duration=duration, start=start, minimum_light=minimum_light, maximum_light=maximum_light, minimum_saturation=minimum_saturation, distance=distance)

    @staticmethod
    def most_common(pixels=None, alpha=False, as_rgba=True):
        pixels = pixels or []
        from collections import Counter
        pixel_counts = Counter(pixels)
        l = [col for col, _ in pixel_counts.most_common() if col[3] >= alpha] if alpha else [col for col, _ in pixel_counts.most_common()]
        return l if as_rgba else [(i[0], i[1], i[2]) for i in l]

    @staticmethod
    def from_pixels(pixels, colors=3, duration=0, start=0, minimum_light=10, maximum_light=60, minimum_saturation=50, distance=40):
        pixels = Palette.most_common(pixels, alpha=30, as_rgba=False)
        minimum_light = minimum_light / 100
        maximum_light = maximum_light / 100
        minimum_saturation = minimum_saturation / 100
        result = []
        distance = (distance / 100) * 255
        from colorsys import rgb_to_hls
        rgb_hls =  tuple((i, rgb_to_hls(*[it / 255 for it in i])) for i in pixels)
        skipped = [0, 0, 0, 0]
        n = len(pixels) / 2
        if colors > len(rgb_hls):
            print("Palette:", "Not enough colors")
            return []
        while colors > len(result):
            if duration and GLib.get_monotonic_time() - start > duration * GLib.TIME_SPAN_SECOND:
                print("Palette:", "Timed out")
                return []
            for rgb, hls in rgb_hls:
                if len(result) >= colors: break
                if rgb in result: continue
                if minimum_light > hls[1]:
                    if skipped[0] > n:
                        minimum_light -= 0.1
                        skipped[0] = 0
                    skipped[0] += 1
                    continue
                if hls[1] > maximum_light:
                    if skipped[1] > n:
                        maximum_light += 0.1
                        skipped[1] = 0
                    skipped[1] += 1
                    continue
                if minimum_saturation > hls[2]:
                    if skipped[2] > n:
                        minimum_saturation -= 0.1
                        skipped[2] = 0
                    skipped[2] += 1
                    continue
                for selected_color in result:
                    if sum((c1 - c2) ** 2 for c1, c2 in zip(rgb, selected_color)) < distance**2:
                        if skipped[3] > n:
                            distance -= 5
                            skipped[3] = 0
                        skipped[3] += 1
                        break
                else: result.append(rgb)
        position = {c: i for i, c in enumerate(pixels)}
        def original_pos(i): return position[i]
        result = sorted(result, key=original_pos)
        if Log.palette: Palette.log_result(result)
        return result

    @staticmethod
    def log_result(result):
        s = str([f"rgb({', '.join([str(it) for it in i])})" for i in result])
        print("Palette", s)
        Task.invoke(Gdk.Display.get_default().get_clipboard().set, s)

class Online:
    headers = {}
    browser_cookies = None
    @staticmethod
    def init():
        try:
            global Soup
            from gi.repository import Soup
        except: return print("Soup not available")
        Online.Cookies = Soup.CookieJarText.new(Path(App.default.data_folder if App.default else DATA, "cookies"))
        Online.Session = Soup.Session(max_conns_per_host=10, max_conns=30)
        Online.Session.add_feature(Online.Cookies)
        user = Online.get_cookie(domain="user.agent", name="user_agent")
        if user: Online.headers.setdefault("User-Agent", user)
        return True

    @staticmethod
    def has_init(): return hasattr(Online, "Cookies")

    @staticmethod
    def Request(url, headers=None, cancellable=None):
        headers = headers or {}
        if not Online.has_init() and not Online.init(): return
        he = {"Referer": url}
        he.update(Online.headers)
        he.update(headers)
        if "User-Agent" in he and "Firefox" in he["User-Agent"]:
            he.setdefault("Sec-Fetch-Dest", "document")
            he.setdefault("Sec-Fetch-Mode", "navigate")
            he.setdefault("Sec-Fetch-Site", "none")
        message = Soup.Message.new("GET", url)
        h = message.get_request_headers()
        for k, v in he.items():
            if h.get_one(k): h.replace(k, v)
            else: h.append(k, v)
        if Log.online: print("Fetching:", message.get_uri().to_string(), "Headers:", he)
        try: return Online.get_data(Online.Session.send_and_read(message, cancellable))
        except Exception as e: print("Request:", e)

    @staticmethod
    def get_data(b, e=None):
        if Task.current() == Task.main():
            d = b.unref_to_data()
            if e:
                e.d = bytes(d)
                Task.invoke(e.set)
            else: return d
        else:
            e = Event()
            Task.invoke(Online.get_data, b, e)
            e.wait()
            return e.d

    @staticmethod
    def MultipartRequest(url, headers=None, fields=None, files=None, cancellable=None):
        headers = headers or {}
        fields = fields or {}
        files = files or {}
        if not Online.has_init() and not Online.init(): return
        multipart = Soup.Multipart.new("multipart/form-data")
        for name, value in fields.items(): multipart.append_form_string(name, value)
        for name, file_path, mime_type, content in files: multipart.append_form_file(name, file_path, mime_type, content)
        message = Soup.Message.new_from_multipart(url, multipart)
        he = {"Referer": url}
        he.update(Online.headers)
        he.update(headers)
        h = message.get_request_headers()
        for k, v in he.items():
            if h.get_one(k): h.replace(k, v)
            else: h.append(k, v)
        if Log.online: print("Fetching:", message.get_uri().to_string(), "Headers:", he)
        try: return Online.get_data(Online.Session.send_and_read(message, cancellable))
        except Exception as e: print("MultipartRequest:", e)

    @staticmethod
    def add_cookie(name="", value="", domain="", path="/", expires=9999999999):
        if not Online.has_init() and not Online.init(): return
        c = Soup.Cookie.new(name, value, domain, path, 1)
        if expires: c.set_expires(expires if isinstance(expires, GLib.DateTime) else GLib.DateTime.new_from_unix_utc(expires))
        Online.Cookies.add_cookie(c)

    @staticmethod
    def get_cookie(name="", domain=""):
        if not Online.has_init() and not Online.init(): return
        for i in Online.Cookies.all_cookies():
            if i.get_name() == name and i.get_domain() == domain: return i.get_value()

    @staticmethod
    def remove_cookie(name="", domain=""):
        if not Online.has_init() and not Online.init(): return
        c = Online.get_cookie(name, domain)
        if c: Online.Cookies.delete_cookie(c)

    @staticmethod
    def do_replace(a, r, t):
        if a.replace_cookies_finish(r): Task.invoke(Online.do_manual_intervention, *t)

    @staticmethod
    def do_manual_intervention(uri, content="", function=None, function_data=None, settings=None, context=None):
        if not Online.has_init() and not Online.init(): return
        if any(i.get_title().split("://", 1)[-1].split("/")[0] == uri.split("://", 1)[-1].split("/")[0] for i in PopupDialog.get_all()): return
        if not settings:
            settings = WebKit.Settings.new()
            settings.set_properties(allow_file_access_from_file_urls=True, allow_top_navigation_to_data_urls=True,  allow_universal_access_from_file_urls=True, default_charset="utf-8", allow_modal_dialogs=True, javascript_can_open_windows_automatically=True, javascript_can_access_clipboard=True, enable_encrypted_media=True, enable_webrtc=True, enable_developer_extras=True, enable_write_console_messages_to_stdout=True, webrtc_udp_ports_range="", disable_web_security=True)
            user_agent = Online.headers.get("User-Agent", "").strip()
            if user_agent and not ("AppleWebKit" in user_agent and "Safari" in user_agent): settings.set_user_agent(user_agent)
            l = settings.get_all_features()
            for i in [l.get(i) for i in range(l.get_length())]:
                if i.get_identifier() in ("SafeBrowsing", "LinkPreconnect", "LinkPreload"): settings.set_feature_enabled(i, False)
                if i.get_identifier() in ("ForceCompositingMode", "DeveloperExtras", "StorageAccessAPIPerPageScope", "AllowUniversalAccessFromFileURLs", "IsFirstPartyWebsiteDataRemovalDisabled", "AllowWebGLInWorkers", "IsThirdPartyCookieBlockingDisabled", "StorageAPI", "StorageAPIEstimate", "DynamicSiteInterventions"): settings.set_feature_enabled(i, True)
        if not context:
            context = WebKit.WebContext()
            context.set_preferred_languages(["en"])
            context.set_cache_model(WebKit.CacheModel.WEB_BROWSER)
            context.set_web_process_extensions_directory(App.default.data_folder.get_path())
        view = WebKit.WebView(web_context=context, settings=settings, network_session=Online.NetworkSession)
        w = PopupDialog(content=ToolbarView(extend_content_to_top_edge=True, content=view), title=uri, content_width=800, content_height=800)
        w.view = view
        w.get_content().add_css_class("dark-blur-background")
        h = HeaderBar()
        h.pack_end(PopupDialogButton())
        w.get_content().add_top_bar(h)
        w.do_closed = Online.do_write_manual_intervention_data
        if function and function_data: function(w, function_data)
        elif function: function(w)
        w.present(Window.current)
        if content: Task.invoke(view.load_html, content, uri)
        else: Task.invoke(view.load_uri, uri)

    @staticmethod
    def Intervention(uri, content="", function=None, function_data=None):
        if not Online.has_init() and not Online.init(): return
        if any(i.get_title().split("://", 1)[-1].split("/")[0] == uri.split("://", 1)[-1].split("/")[0] for i in Dialog.get_all()): return
        Task.invoke(Online.start_intervention, [uri, content, function, function_data])

    @staticmethod
    def BrowserIntervention(uri):
        l = []
        if FLATPAK_ID:
            try:
                data = get_parent(get_parent(App.default.data_folder))
                if "org.mozilla.firefox" in list_dir(data):
                    data = Path(data, "org.mozilla.firefox", "config", "mozilla", "firefox")
                    l.append(data)
            except: pass
        l.append(Path(HOME, ".mozilla", "firefox"))
        if sys.platform.startswith("win"): l.append(Path(GLib.getenv("APPDATA") or "", "Mozilla", "Firefox", "Profiles"))
        for data in l:
            i = Path(data, "installs.ini")
            if exists(i):
                profile = next((it for it in get_contents(i).decode().split("\n") if it.startswith("Default=")), "").split("=", 1)[-1]
                if profile:
                    c = Path(data, profile, "cookies.sqlite")
                    if exists(c):
                        Online.browser_cookies = c
                break
        if not Online.browser_cookies: return
        for i in Data(Online.browser_cookies, readonly=True).read(table="moz_cookies", return_dict=True, force_tuple=True):
            c = Soup.Cookie.new(i.get("name", "unnamed"), i.get("value", ""), i.get("host", ""), i.get("path", "/"), 0)
            c.set_expires(GLib.DateTime.new_from_unix_utc(i["expiry"] / 1e3))
            c.set_secure(i.get("isSecure", False))
            r = i.get("sameSite", 256)
            if r != 256:
                try: c.set_same_site_policy(r)
                except Exception as e: print("BrowserIntervention:", e)
            c.set_http_only(i.get("isHttpOnly", False))
            Online.Cookies.add_cookie(c)
        if GLib.getenv("USER_AGENT"):
            user_agent = GLib.getenv("USER_AGENT")
        else:
            version = next((it for it in get_contents(Path(get_parent(Online.browser_cookies), "compatibility.ini")).decode().split("\n") if it.startswith("LastVersion=")), "").split("=", 1)[-1].split("_", 1)[0] or "159.0"
            platform = "X11; Linux x86_64" if sys.platform == "linux" else "Windows NT 10.0; Win64; x64"
            user_agent = f"Mozilla/5.0 ({platform}; rv:{version}) Gecko/20100101 Firefox/{version}"
        Online.add_cookie(name="user_agent", value=user_agent, domain="user.agent")
        Online.headers.setdefault("User-Agent", user_agent)
        launch(uri)

    @staticmethod
    def start_intervention(args, **kwargs):
        if not hasattr(Online, "NetworkSession"):
            try:
                global WebKit
                from gi.repository import WebKit
            except Exception as e:
                if not Online.browser_cookies: Task.invoke(Toast, "No WebKit found")
                Online.BrowserIntervention(args[0])
                return
            Online.NetworkSession = WebKit.NetworkSession.new_ephemeral()
            Online.NetworkSession.set_itp_enabled(False)
            Online.NetworkSession.set_tls_errors_policy(WebKit.TLSErrorsPolicy.IGNORE)
            l = [i for i in Online.Cookies.all_cookies() if not i.get_name() == "user_agent" and i.get_domain() == "user.agent"]
            if l:
                Online.NetworkSession.get_cookie_manager().replace_cookies(l, None, Online.do_replace, args)
                return
        Task.invoke(Online.do_manual_intervention, *args, **kwargs)

    @staticmethod
    def write_cookies(a, r, user_agent):
        l = a.get_all_cookies_finish(r)
        for i in l: Online.add_cookie(name=i.get_name(), value=i.get_value(), domain=i.get_domain(), path=i.get_path(), expires=i.get_expires())
        Online.add_cookie(name="user_agent", value=user_agent, domain="user.agent")
        Online.headers.setdefault("User-Agent", user_agent)

    @staticmethod
    def do_write_manual_intervention_data(w):
        if not w or not hasattr(w, "view"): return
        w.view.get_network_session().get_cookie_manager().get_all_cookies(None, Online.write_cookies, w.view.get_settings().get_user_agent())
        Task.invoke(w.view.load_uri, "")
        Task.invoke(w.view.terminate_web_process)
        w.view = None
        w.do_dispose()

from threading import Event, Thread, current_thread, main_thread

class Task:
    def __init__(self, f, *args, gio=False, **kwargs):
        super().__init__()
        self.gio = gio
        self.target = f
        self.args = args
        self.kwargs = kwargs

    @staticmethod
    def gio_run(t, *args):
        try:
            t.target(*t.args, **t.kwargs)
        except Exception as e: print("Task:", e)
        del t.target
        del t.args
        del t.kwargs

    def start(self):
        if Log.task: print("Task start", self.target, self.args, self.kwargs)
        if self.gio:
            t = Gio.Task()
            t.target = self.target
            t.args = self.args
            t.kwargs = self.kwargs
            Task.invoke(t.run_in_thread, self.__class__.gio_run)
        else:
            t = Thread(daemon=True)
            t._target = self.target
            t._args = self.args
            t._kwargs = self.kwargs
            t.start()
        del self.target
        del self.args
        del self.kwargs

    current = current_thread
    main = main_thread

    @staticmethod
    def invoke(function, *args, priority=GLib.PRIORITY_DEFAULT_IDLE, log=True, **kwargs):
        if log and Log.task: print(f"Task invoke ({priority}): ", function, args, kwargs)
        def f():
            if function:
                if args and kwargs: function(*args, **kwargs)
                elif kwargs: function(**kwargs)
                elif args: function(*args)
                else: function()
        if function:
            if priority == GLib.PRIORITY_DEFAULT_IDLE: GLib.idle_add(f)
            else: GLib.MainContext.default().invoke_full(priority, f)

class Button:
    def __new__(cls, t=Gtk.Button, callback=None, bindings=(), **kwargs):
        for i in ("icon_name", "start_icon_name", "end_icon_name"):
            if i in kwargs and not kwargs[i].endswith("-symbolic"):
                kwargs[i] = kwargs[i] + "-symbolic"
        button = t(**kwargs)
        if callback: button.connect("activated" if t == ButtonRow else "clicked" if type(button) == Gtk.Button else "notify::active", callback)
        for b in bindings:
            source = button if b[0] == None else b[0]
            source.bind_property(b[1], b[2] if b[2] else button, b[3], b[4] if len(b) >= 5 and b[4] else DEFAULT_BIND, b[5] if len(b) >= 6 else None)
        return button

class TabButton(Bin):
    @GObject.Property(type=GObject.Object)
    def view(self): return getattr(self, "_view", None)

    @view.setter
    def view(self, value):
        if getattr(self, "binding", None): self.binding.unbind()
        self._view = value
        if self.view:
            self.binding = self.view.bind_property("n-pages", self.overview_button.get_child().get_last_child(), "label", DEFAULT_BIND, self.__class__.overview_label)
            self.set_child(self.overview_button)
        else:
            self.binding = None
            self.set_child(self.new_tab_button)

    def __init__(self, **kwargs):
        kwargs.setdefault("css_name", "tabbutton")
        kwargs.setdefault("valign", Gtk.Align.CENTER)
        kwargs.setdefault("halign", Gtk.Align.CENTER)
        self.new_tab_button = Button(css_classes=["flat"], icon_name="tab-new", tooltip_text="New Tab", callback=self.__class__.do_new)
        overlay = Gtk.Overlay(child=Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER))
        overlay.add_overlay(Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["numeric"]))
        overlay.get_last_child().bind_property("label", overlay.get_child(), "icon-name", DEFAULT_BIND, self.__class__.icon_bind)
        self.overview_button = Button(css_classes=["flat"], child=overlay, tooltip_text="View Open Tabs", callback=self.__class__.do_overview)
        super().__init__(**kwargs)
        self.view = self.view

    @staticmethod
    def icon_bind(b, v): return "tab-counter-symbolic" if v else "tab-overflow-symbolic"

    @staticmethod
    def overview_label(b, v): return str(v) if 99 >= v else ""

    def get_overview(self, current=True):
        overview = self.get_ancestor(TabOverview)
        if not current:
            overview.view = self.view
        if overview and overview.get_view():
            view = overview.get_view()
            stack = view.get_parent()
            if not current and isinstance(stack, Stack) and view != stack.get_visible_child(): stack.set_visible_child(view)
        return overview

    @staticmethod
    def do_new(b):
        self = b.get_ancestor(TabButton)
        overview = self.get_overview()
        if overview: overview.emit("create-tab")

    @staticmethod
    def do_overview(b):
        self = b.get_ancestor(TabButton)
        overview = self.get_overview(current=False)
        if overview: overview.set_open(not overview.get_open())

class Progress:
    @staticmethod
    def start(p):
        Progress.stop(p)
        if p:
            p.task = True
            p.task = GLib.timeout_add(100, Progress.do_pulse, p)

    @staticmethod
    def stop(p):
        if hasattr(p, "task"):
            if isinstance(p.task, int):
                GLib.source_remove(p.task)
            del p.task

    @staticmethod
    def do_pulse(p):
        p.pulse()
        if hasattr(p, "task"): return True
        else: Progress.stop(p)

class Spawner:
    host = None
    def __init__(self, command, read_func=None, pty=False, detach=False, host=True, input=None, cancellable=None):
        self.output = ""
        self.return_code = None
        if host and FLATPAK_ID and self.__class__.host == None:
            self.__class__.host = not "Portal call failed" in Spawner(["flatpak-spawn", "--host", "true"], pty=True, host=False).output
        read_func = read_func or self.__class__.read_all
        if isinstance(command, str): command = GLib.shell_parse_argv(command)[-1]
        if FLATPAK_ID and host and self.__class__.host:
            command[0] = command[0].split(ROOT, 1)[-1]
            command = ["flatpak-spawn", "--host", "--watch-bus"] + command
        from os import read, close, execvp
        from select import select
        from codecs import getincrementaldecoder
        from subprocess import Popen, PIPE, DEVNULL
        if detach:
            def detach():
                from signal import signal, SIGHUP, SIG_IGN
                return signal(SIGHUP, SIG_IGN)
            self.pid = Popen(command, stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, start_new_session=True).pid
            return
        if pty:
            from pty import fork as pty_fork
            self.pid, read_fd = pty_fork()
            self.input_fd = read_fd
            if self.pid == 0: execvp(command[0], command)
        else:
            self.process = Popen(command, stdin=PIPE, stdout=PIPE, stderr=PIPE)
            if input != None:
                self.process.stdin.write(input.encode() if isinstance(input, str) else input)
                self.process.stdin.close()
                self.return_code = self.process.wait()
                return
            self.pid = self.process.pid
            self.input_fd = self.process.stdin.fileno()
            read_fd = self.process.stdout.fileno()
        decoder = getincrementaldecoder("utf-8")()
        while True:
            if cancellable and cancellable.is_cancelled():
                if pty:
                    from os import kill
                    from signal import SIGKILL
                    try: kill(self.pid, SIGKILL)
                    except ProcessLookupError: pass
                else:
                    self.process.terminate()
                break
            ready, _, _ = select([read_fd], [], [], 0.2)
            if ready:
                try:
                    data = read(read_fd, 4096)
                except OSError: break
                if not data: break
                if read_func:
                    text = decoder.decode(data)
                    if read_func(self, text): break
                elif hasattr(self, "read"):
                    if self.read(data.decode()): break
            if not pty and self.process.poll() != None: break
        if pty:
            close(read_fd)
            from os import waitpid, WIFEXITED, WEXITSTATUS, WIFSIGNALED, WTERMSIG
            _, status = waitpid(self.pid, 0)
            if WIFEXITED(status):
                self.return_code = WEXITSTATUS(status)
            elif WIFSIGNALED(status):
                self.return_code = -WTERMSIG(status)
        else:
            self.process.stdout.close()
            self.process.stdin.close()
            self.return_code = self.process.wait()
        self.input_fd = None

    def read_all(self, text):
        self.output += text
        return False

    def write(self, t=""):
        if isinstance(t, str): t = t.encode()
        from os import write
        write(self.input_fd, t + b"\n")

class Install:
    info = False
    icons = True
    utils = True
    app = True
    bin = True
    desktop = True
    metainfo = True
    bin_location = "bin"
    extra = False

    def __init__(self):
        if ARGS[0].startswith(PACKAGE_LOCATION):
            print("Already installed...")
            sys.exit()
        if Install.icons: Install.do_icons()
        if Install.utils: Install.do_utils()
        if Install.app: Install.do_app()
        if Install.info and Install.desktop: Install.do_desktop(Install.info, force=True)
        if Install.info and Install.metainfo: Install.do_metainfo(Install.info)
        if Install.info and Install.bin: Install.do_bin(Install.info)
        if Install.extra: Install.extra()
        sys.exit()

    @staticmethod
    def do_desktop(info, force=False):
        p = Path(SYSTEM_DATA[-1], "applications", f"{info['ID']}.desktop")
        if exists(p):
            if force: delete(p)
            else: return
        print("Installing Desktop Entry")
        desktop = f'[Desktop Entry]\nType=Application\nName={info["Name"]}\nComment={info["Comment"]}\nIcon={info["ID"]}\nTerminal=false\nExec={info["Binary"]}'
        if info["MimeTypes"]:
            desktop += f" %U"
        for i in ("Categories", "Keywords", "MimeTypes"):
            if info[i]:
                desktop += f"\n{i.strip('s') if i == 'MimeTypes' else i}={';'.join(info[i])}"
        set_contents(p, contents=desktop)

    @staticmethod
    def do_metainfo(info):
        print("Installing MetaInfo")
        d = "<?xml version='1.0' encoding='utf-8'?><component type='desktop-application'><metadata_license>MIT</metadata_license>"
        for i in ("ID", "Name"):
            d += f"<{i.lower()}>{info[i]}</{i.lower()}>"
        d += "<branding>"
        for n, i in enumerate(info["Branding"]):
            d += f"<color type='primary' scheme_preference='{'light' if n == 0 else 'dark'}'>{i}</color>"
        d += f"</branding><description>{info['Description']}</description><developer id='{info['ID'].rsplit('.', 1)[0]}'><name>{info['Developer']}</name></developer>"
        for t in ("Keywords", "Categories"):
            d += f"<{t.lower()}>"
            tt = t.replace("ies", "y").rstrip("s").lower()
            for i in info[t]:
                d += f"<{tt}>{i}</{tt}>"
            d += f"</{t.lower()}>"
        d += f"<summary>{info['Comment']}</summary><launchable type='desktop-id'>{info['ID']}.desktop</launchable><icon type='stock'>{info['ID']}</icon><url type='bugtracker'>{info['Issue URL']}</url>"
        for i in ("homepage", "vcs-browser"):
            d += f"<url type='{i}'>{info['Website']}</url>"
        d += "<content_rating type='oars-1.1'>"
        for i in info["Ratings"]:
            for k, v in i:
                d += f"<content_attribute id='{k}'>{v}</content_attribute>"
        d += "</content_rating><releases>"
        for i in info["Release Notes"]:
            d += f"<release version='{i[0]}' date='{i[1]}'><description>{i[2]}</description></release>"
        d += "</releases>"
        if info["Screenshots"]:
            d += "<screenshots>"
            for n, i in enumerate(info["Screenshots"]):
                d += "<screenshot{' type=\'default\'' if if n == 0 else ''><image>{i[0]}</image><caption>{i[1]}</caption></screenshot>"
            d += "</screenshots>"
        d += "<supports>"
        for k, v in info["Supports"].items():
            for i in v:
                d += f"<{k}>{i}</{k}>"
        d += f"</supports><provides><binary>{info['Binary']}</binary>"
        for i in info["MimeTypes"]:
            d += f"<mediatype>{i}</mediatype>"
        d += f"</provides><project_license>{info['License'].name.split('_')[0]}</project_license></component>"
        set_contents(Path(SYSTEM_DATA[-1], "metainfo", f"{info['ID']}.metainfo.xml"), contents=d)

    @staticmethod
    def do_app():
        folder = get_parent(__file__)
        pys = [i for i in list_dir(folder) if i.endswith(".py") and not i == "Utils.py"]
        for i in pys:
            print(f"Installing {i.rstrip('.py')}")
            copy(Path(folder, i), Path(PACKAGE_LOCATION, i))

    @staticmethod
    def do_bin(info):
        print("Installing Binary")
        folder = get_parent(__file__)
        pys = [i for i in list_dir(folder) if i.endswith(".py") and not i == "Utils.py"]
        file = next((i.rstrip(".py") for i in pys if i.rstrip(".py").lower() == info["Binary"].lower()), False)
        if not file: return
        c = f"#!/bin/python\nfrom {file} import main\nmain()"
        f = Path(Install.bin_location, info["Binary"])
        set_contents(f, contents=c)
        GLib.chmod(f, 0o755)

    @staticmethod
    def do_utils():
        print("Installing Utils")
        folder = get_parent(__file__)
        f = "Utils.py"
        copy(Path(folder, f), Path(PACKAGE_LOCATION, f))

    @staticmethod
    def do_icons():
        print("Installing Icons")
        folder = get_parent(__file__)
        icons = [i for i in list_dir(folder) if i.endswith(".svg")]
        if not icons: return
        icons_folder = Path(SYSTEM_DATA[-1], "icons", "hicolor")
        app_icon = next((i for i in icons if i.startswith(App.default.get_application_id()) and not i.endswith("-symbolic.svg")), None) if App.default else None
        app_symbolic_icon = next((i for i in icons if i.startswith(App.default.get_application_id()) and i.endswith("-symbolic.svg")), None) if App.default else None
        icons = [i for i in icons if not i == app_icon and not i == app_symbolic_icon]
        symbolic = [i for i in icons if i.endswith("-symbolic.svg")]
        normal = [i for i in icons if not i in symbolic]
        if app_icon: copy(Path(folder, app_icon), Path(icons_folder, "scalable", "apps", app_icon))
        if app_symbolic_icon: copy(Path(folder, app_symbolic_icon), Path(icons_folder, "symbolic", "apps", app_symbolic_icon))
        if FLATPAK_ID:
            icons_folder = Path(SYSTEM_DATA[-1], App.default.get_application_id())
            for i in normal: copy(Path(folder, i), Path(icons_folder, i))
            for i in symbolic: copy(Path(folder, i), Path(icons_folder, i))
        else:
            for i in symbolic: copy(Path(folder, i), Path(icons_folder, "symbolic", "actions", i))
            for i in normal: copy(Path(folder, i), Path(icons_folder, "scalable", "actions", i))

def unique_name(i, d, suffix=" ", start=False, end="", n=1):
    new = i
    if start:
        new = f"{i}{suffix}{n}{end}"
    if isinstance(d, Gio.File):
        new = d.get_child(i + end)
        while exists(new):
            n += 1
            new = d.get_child(f"{i}{suffix}{n}{end}")
    else:
        while new in d:
            n += 1
            new = f"{i}{suffix}{n}{end}"
    return new

def after_launch(a, r):
    try:
        r = a.launch_finish(r)
    except Exception as e:
        r = False
        if not "dismissed" in str(e): Toast(str(e).split(":", 1)[-1])
    print("Launched" if r else "Could not launch", a.get_uri() if isinstance(a, Gtk.UriLauncher) else a.get_file())

def launch(arg, folder=False, ask=True):
    if isinstance(arg, str):
        if "://" in arg:
            arg = Gio.File.new_for_uri(arg)
        else:
            arg = Gio.File.new_for_path(arg)
    f = Gtk.FileLauncher.new()
    f.set_always_ask(ask)
    f.set_file(arg)
    if not FLATPAK_ID and folder: f.open_containing_folder()
    else: f.launch(callback=after_launch)

def clamp_size(size, w, h):
    if size and max(w, h) > size:
        s = size / max(w, h)
        w, h = int(w * s), int(h * s)
    return (w, h)

def get_adjacent_items(lst, item):
    if item not in lst: return None, None
    index = lst.index(item)
    previous_item = lst[index - 1] if index > 0 else None
    next_item = lst[index + 1] if index < len(lst) - 1 else None
    return previous_item, next_item

def Path(*args):
    if not args: return SEPARATOR
    s = get_path(args[0]).rstrip(SEPARATOR) + SEPARATOR
    if SEPARATOR == "/" and not s.startswith(SEPARATOR):
        s = SEPARATOR + s
    for i in args[1:]:
        if not i or i == SEPARATOR: continue
        s += get_path(i).strip(SEPARATOR) + SEPARATOR
    return s.rstrip(SEPARATOR) or SEPARATOR

def basename(*args):
    for i in args:
        p = get_path(i).rstrip(SEPARATOR)
        return p.rsplit(SEPARATOR, 1)[-1] or p

def get_parent(*args, path=True):
    for i in args: return ("" if path else (i.split("://", 1)[0] + "://")) + (get_path(i) if path else i.split("://", 1)[-1]).rsplit(SEPARATOR, 1)[0]

def get_path(i):
    if isinstance(i, str): return uri_decode(i) if "://" in i else i
    if isinstance(i, Gio.File): return i.get_path()

def exists(*args): return all((not Spawner(["test", "-e", get_path(i)], host=False).return_code for i in args)) if sys.platform == "linux" else all(Gio.File.new_for_path(get_path(i)).query_exists() for i in args)
def is_dir(*args, cancellable=None): return all((not Spawner(["test", "-d", get_path(i)], host=False).return_code for i in args)) if sys.platform == "linux" else all(Gio.File.new_for_path(get_path(i)).query_file_type(Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, cancellable) == Gio.FileType.DIRECTORY for i in args)
def is_link(*args): return all((not Spawner(["test", "-L", get_path(i)], host=False).return_code for i in args)) if sys.platform == "linux" else all(Gio.File.new_for_path(get_path(i)).query_file_type(Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, cancellable) == Gio.FileType.SYMBOLIC_LINK for i in args)

def set_contents(*args, contents=""):
    for i in args:
        parent = get_parent(get_path(i))
        if not exists(parent): make_dirs(parent)
        GLib.file_set_contents(get_path(i), contents.encode() if isinstance(contents, str) else contents)

def get_contents(*args, b=False):
    for i in args: return Gio.File.new_for_path(get_path(i)).load_bytes()[0] if b else GLib.file_get_contents(get_path(i))[-1]

def delete(*args, cancellable=None, progress=None):
    Progress.start(progress)
    for i in args:
        if cancellable and cancellable.is_cancelled(): return
        if sys.platform == "linux": Spawner(["rm", "-rf", get_path(i)], host=False, cancellable=cancellable)
        else:
            i = get_path(i)
            if is_dir(i):
                for it in list_dir(i): delete(Path(i, it), cancellable=cancellable, progress=progress)
                Gio.File.new_for_path(i).delete(cancellable)
            else:
                Gio.File.new_for_path(i).delete(cancellable)
    Progress.stop(progress)

def copy(o, n, cancellable=None, progress=None):
    if cancellable and cancellable.is_cancelled(): return
    Progress.start(progress)
    o, n = get_path(o), get_path(n)
    make_dirs(get_parent(n))
    if sys.platform == "linux": Spawner(["cp", "-dpRf", o, n], host=False, cancellable=cancellable)
    else:
        if is_dir(o):
            for i in list_dir(o): copy(Path(o, i), Path(n, i), cancellable=cancellable, progress=progress)
        else: Gio.File.new_for_path(o).copy(Gio.File.new_for_path(n), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS, cancellable)
    Progress.stop(progress)

def make_dirs(*args, exist_ok=True):
    for i in args:
        if not i or (exists(i) and exist_ok): continue
        if sys.platform == "linux": Spawner(["mkdir", "-p", get_path(i)], host=False)
        else: Gio.File.new_for_path(get_path(i)).make_directory_with_parents()

def list_dir(*args):
    for i in args:
        if sys.platform == "linux": return str_to_list(Spawner(["ls", "-A1", get_path(i)], host=False).output)
        d = GLib.Dir.open(get_path(i), 0)
        l = []
        while not l or l[-1] != None: l.append(d.read_name())
        d.close()
        return l[:-1]

def walk(*args, t=False, sort=None):
    sort = sort or alphabetical_sort
    if t == False:
        t = []
    for i in args:
        r = get_path(i)
        l = sorted(list_dir(r), key=sort)
        d = sorted([it for it in l if is_dir(Path(r, it))], key=sort)
        t.append((r, d, [it for it in l if not it in d]))
        for it in d: walk(Path(r, it), t=t, sort=sort)
    return t

def format_time(nanoseconds):
    if nanoseconds == None or nanoseconds < 0: return "--:--"
    try:
        from gi.repository import Gst
        seconds = nanoseconds // Gst.SECOND
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        seconds = seconds % 60
        if hours: return f"{hours}:{minutes:02}:{seconds:02}"
        return f"{minutes}:{seconds:02}"
    except: return "--:--"

def format_duration(seconds=0):
    seconds = int(seconds)
    seconds_in_minute = 60
    seconds_in_hour = 60 * seconds_in_minute
    seconds_in_day = 24 * seconds_in_hour
    seconds_in_month = 30 * seconds_in_day
    seconds_in_year = 365 * seconds_in_day
    years, remainder = divmod(seconds, seconds_in_year)
    months, remainder = divmod(remainder, seconds_in_month)
    days, remainder = divmod(remainder, seconds_in_day)
    hours, remainder = divmod(remainder, seconds_in_hour)
    minutes, seconds = divmod(remainder, seconds_in_minute)
    parts = []
    if years: parts.append(f"{years} year" if years == 1 else f"{years} years")
    if months: parts.append(f"{months} month" if months == 1 else f"{months} months")
    if days: parts.append(f"{days} day" if days == 1 else f"{days} days")
    if hours: parts.append(f"{hours} hour" if hours == 1 else f"{hours} hours")
    if minutes: parts.append(f"{minutes} minute" if minutes == 1 else f"{minutes} minutes")
    if seconds: parts.append(f"{seconds} second" if seconds == 1 else f"{seconds} seconds")
    if not parts: return "0 seconds"
    return human_readable_join(parts)

def extract_initials_from_text(text):
    if not text: return
    text = text.upper().strip()
    normalized = GLib.utf8_normalize(text, -1, GLib.NormalizeMode.DEFAULT_COMPOSE)
    if normalized == None: return
    initials = normalized[0]
    last_space = normalized.rfind(" ")
    if last_space != -1 and last_space + 1 < len(normalized):
        initials += normalized[last_space + 1]
    return initials
def str_hash(s):
    h = 5381
    for c in s.encode():
        if c >= 128:
            c -= 256
        h = (h * 33 + c) & 0xffffffff
    return h
def get_enum(enum): return dict((i, getattr(enum, i)) for i in dir(enum) if i.isupper() and isinstance(getattr(enum, i), int))
def list_to_str(s=[]): return "\n".join([i.strip() for i in s if i.strip()])
def str_to_list(s=""): return [i.strip() for i in (s or "").split("\n") if i.strip()]
def has_parent(a, b): return get_parent(a.rstrip("/")).rstrip("/") == b.rstrip("/")
def has_prefix(a, b): return a.startswith(b.rstrip("/") + "/")
def uri_decode(i):
    v = i
    if i.startswith("file://"):
        try:
            v = GLib.filename_from_uri(i)[0]
        except:
            v = GLib.Uri.unescape_string(i).split("file://", 1)[-1]
    else:
        v = GLib.Uri.unescape_string(i)
    return v
def uri_encode(i):
    if not i.startswith("/"): return "file://" + GLib.Uri.escape_string(i)
    return GLib.filename_to_uri(i)
def uri_relative_encode(i):
    if not "://" in i and not i.startswith("/"): return uri_encode(Path(App.default.data_folder if App.default and App.default.data_folder else DATA, i))
    if i.startswith("file://") and not i.startswith("file:///"): return uri_encode(Path(App.default.data_folder if App.default and App.default.data_folder else DATA)).rstrip("/") + "/" + i.split("file://", 1)[-1]
    return i if "://" in i else uri_encode(i)
def file_str(i): return i.get_path() or i.get_uri()
def file_repr(i): return f"Gio.File ({i.get_path() or i.get_uri()})"
def human_readable_join(l): return " and ".join(", ".join(l).rsplit(", ", 1))
def split_into_n(lst, n): return [lst[i:i + n] for i in range(0, len(lst), n)]
def str_to_int(i): return int(i) if type(i) == str and i.isdigit() else 0
def unpack_bind(b, v): return v.unpack()
def bool_bind(b, v): return bool(v)
def int_bind(b, v): return int(v)
def str_bind(b, v): return str(v)
def string_bind(b, v): return v.get_string() if hasattr(v, "get_string") else ""
def invert_bool_bind(b, v): return not bool(v)
def invert_unpack_bind(b, v): return not v.unpack()
def font_bind(b, v): return v.to_string() if hasattr(v, "to_string") else Pango.FontDescription.from_string(v if isinstance(v, str) else None)
def selected_bind(b, v):
    target = b.get_property("target")
    model = target if isinstance(target, Gio.ListModel) else target.get_model() if hasattr(target, "get_model") else False
    if not model: return Gtk.INVALID_LIST_POSITION
    return model.find(v)
def selected_item_bind(b, v):
    model = False
    for i in ("target", "source"):
        target = b.get_property(i)
        model = target if isinstance(target, Gio.ListModel) else target.get_model() if hasattr(target, "get_model") else False
        if model: break
    if type(v) == int:
        if not model: return ""
        i = model.get_item(v)
        if isinstance(i, Gtk.StringObject):
            i = i.get_string()
        return i
    else:
        if not model: return Gtk.INVALID_LIST_POSITION
        return model.find(v)
def get_variant(v): return GLib.Variant("d" if type(v) == float else "s" if type(v) == str else "i" if type(v) == int else "b", v)
def variant_bind(b, v): return get_variant(v)
def convert_bind(b, v): return v
def alphabetical_sort(e): return GLib.utf8_collate_key_for_filename(e.get_path() if isinstance(e, Gio.File) else str(e), -1)
def id_sort(i): return int(i.id if hasattr(i, "id") else i.get("ID", "0") or 0)
def datetime_sort(i): return i.to_unix()
def current_page(n, l): return (n - 1) // l + 1
def total_pages(t, l): return (t + l - 1) // l
def is_online(i): return (i.get_uri() if isinstance(i, Gio.File) else i).startswith(("http://", "https://"))
def print_args(*args): print(args)
def return_0(*_): return 0
def return_1(*_): return 1
def return_random_negative_500(*_): return GLib.random_int_range(-500, 500)
def return_random_500(*_): return GLib.random_int_range(0, 500)
def return_false(*_): return False
def return_true(*_): return True
def return_ind_0(i): return i[0]
def return_ind_1(i): return i[1]
def queue_resize(*args):
    i = next((it for it in args if hasattr(it, "queue_resize")), None)
    if i: i.queue_resize()
def queue_draw(*args):
    i = next((it for it in args if hasattr(it, "queue_draw")), None)
    if i: i.queue_draw()
def nothing(*_): return

Gio.File.__str__ = file_str
Gio.File.__repr__ = file_repr

VersionInfo = sys.version_info
ARGS = sys.argv

SEPARATOR = GLib.DIR_SEPARATOR_S
CWD = HERE = GLib.get_current_dir()
HOME = GLib.get_home_dir()
SYSTEM_DATA = GLib.get_system_data_dirs()
SYSTEM_CONFIG = GLib.get_system_config_dirs()
DATA = GLib.get_user_data_dir()
CONFIG = GLib.get_user_config_dir()
CACHE = GLib.get_user_cache_dir()
TRASH = Path(DATA, "Trash")
FLATPAK_ID = GLib.getenv("FLATPAK_ID")
ROOT = Path("run", "host", "root") if FLATPAK_ID else SEPARATOR

DEFAULT_BIND = GObject.BindingFlags.DEFAULT | GObject.BindingFlags.SYNC_CREATE
SYNC_BIND = DEFAULT_BIND | GObject.BindingFlags.BIDIRECTIONAL
INVERT_BIND = DEFAULT_BIND | GObject.BindingFlags.INVERT_BOOLEAN

PACKAGE_LOCATION = Path("lib", f"python{VersionInfo.major}.{VersionInfo.minor}", "site-packages")

def do_gst():
    try:
        global Gst
        from gi.repository import Gst
        if not Gst.is_initialized():
            Gst.init()
            registry = Gst.Registry.get()
            for name, rank in (("avdec_gif", 256), ("gifdec", 0)):
                feature = registry.find_feature(name, Gst.ElementFactory)
                if not feature: break
                feature.set_rank(rank)
        if not MediaStream.PAINTABLE_SINK:
            MediaStream.PAINTABLE_SINK = Gst.ElementFactory.find("gtk4paintablesink")
    except:
        Gst = False

class LogObject(ListObject):
    type = GObject.Property(type=str)
    time = GObject.Property(type=GLib.DateTime)
    message = GObject.Property(type=str)

class LogItem(ListItem):
    def __init__(self):
        super().__init__(child=Gtk.Box(halign=Gtk.Align.START))
        self.time = Title(halign=Gtk.Align.START, valign=Gtk.Align.CENTER, wrap=False, selectable=True, css_classes=["time"], xalign=0)
        self.message = Title(valign=Gtk.Align.CENTER, selectable=True, css_classes=["message"], xalign=0)
        self.get_child().append(self.time)
        Log.instance.bind_property("time", self.time, "visible", DEFAULT_BIND)
        self.get_child().append(self.message)

    def bind(self):
        self.bindings = [self.item.bind_property("time", self.time, "label", DEFAULT_BIND, self.__class__.time_bind), self.item.bind_property("type", self.message, "name", DEFAULT_BIND), self.item.bind_property("message", self.message, "label", DEFAULT_BIND)]

    @staticmethod
    def time_bind(b, v): return v.format("%T") if v else ""

class Log(PopupDialog):
    instance = None
    palette = False
    online = False
    toast = True
    task = False
    mediastream = False
    paintabletask = False
    command = GObject.Property(type=Gtk.TextView)
    time = GObject.Property(type=bool, default=False)
    list = GObject.Property(type=List, default=List(LogObject))

    def __init__(self):
        listview = Gtk.ListView(factory=LogItem.factory)
        listview.set_css_classes([])
        overlay = Gtk.Overlay(child=ScrolledWindow(child=listview))
        toolbar = ToolbarView(vexpand=True, content=overlay)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(toolbar)
        super().__init__(title="Log", default_width=360, default_height=364, content=box)
        actions = Gio.SimpleActionGroup()
        box.insert_action_group("log", actions)
        self.add_action = actions.add_action
        self.lookup_acction = actions.lookup_action
        listview.set_model(Gtk.NoSelection(model=self.list))
        self.add_css_class("log")
        from re import compile as Regex
        self.__class__.ansi_escape = Regex(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
        overlay.add_overlay(StatusPage(title="Empty", icon_name="preferences-system-notifications-symbolic"))
        self.list.bind_property("n-items", overlay.get_last_child(), "visible", DEFAULT_BIND, invert_bool_bind)
        header = HeaderBar()
        d = dict((i, "log." + i.lower().replace(" ", "-")) for i in ("Toast", "Online", "Task", "Palette", "MediaStream", "PaintableTask"))
        m = Menu(d)
        for i in d:
            a = Gio.SimpleAction.new_stateful(i.lower().replace(" ", "-"), None, get_variant(getattr(self, i.lower().replace(" ", "_"))))
            a.connect("notify::state", self.__class__.action_state_changed)
            self.add_action(a)
        header.pack_start(Button(t=Gtk.ToggleButton, bindings=[(self, "time", None, "active", SYNC_BIND)], tooltip_text="Time", icon_name="preferences-system-time"))
        header.pack_end(Button(t=Gtk.MenuButton, css_classes=("flat",), icon_name="open-menu", menu_model=m, tooltip_text="Options"))
        header.pack_end(PopupDialogButton())
        header.pack_end(Button(bindings=[(self.list, "n-items", None, "visible", DEFAULT_BIND, bool_bind)], callback=self.__class__.clear_all, tooltip_text="Clear All", icon_name="edit-clear-all", css_classes=("flat", "circular", "destructive-action",)))
        toolbar.add_top_bar(header)
        self.command = Gtk.TextView(valign=Gtk.Align.END)
        self.command.set_css_classes([])
        box.append(self.command)
        Log.instance = self
        if getattr(sys, "stderr", False):
            self.__class__.stderr = sys.stderr
            sys.stderr.original_write = sys.stderr.write
            sys.stderr.write = self.__class__.add_error
        if getattr(sys, "stdout", False):
            self.__class__.stdout = sys.stdout
            sys.stdout.original_write = sys.stdout.write
            sys.stdout.write = self.__class__.add_out
        if getattr(sys, "excepthook", False):
            self.__class__.default_excepthook = sys.excepthook
            sys.excepthook = self.__class__.handle_error

    @staticmethod
    def action_state_changed(a, s): setattr(Log, a.get_name(), a.get_state().unpack())

    @staticmethod
    def on_key_pressed(e, v, c, s):
        if v == Gdk.KEY_Return and not Gdk.ModifierType.SHIFT_MASK in s:
            g = globals()
            from inspect import currentframe
            frame = currentframe()
            n = 0
            while frame and 4 > n:
                n += 1
                g = frame.f_globals
                frame = frame.f_back
            self = PopupDialog.get_self(e.get_widget())
            if self:
                exec(self.command.get_buffer().get_property("text"), g, g)
                return True

    @staticmethod
    def handle_error(*args):
        if Log.instance:
            Log.default_excepthook(*args)
            Log.instance.present()

    @staticmethod
    def clear_all(b):
        self = PopupDialog.get_self(b)
        if self: self.list.replace()

    @staticmethod
    def add_error(text):
        if getattr(Log.instance, "stderr", False): Log.instance.stderr.original_write(text)
        if Log.instance and text.strip():
            if len(Log.instance.list) > 50: Log.instance.list.remove(0)
            Log.instance.list.append(LogObject(type="error", time=GLib.DateTime.new_now_local(), message=Log.ansi_escape.sub("", text).strip()))

    @staticmethod
    def add_out(text):
        if getattr(Log.instance, "stdout", False): Log.instance.stdout.original_write(text)
        if Log.instance and text.strip():
            if len(Log.instance.list) > 50: Log.instance.list.remove(0)
            Log.instance.list.append(LogObject(type="out", time=GLib.DateTime.new_now_local(), message=Log.ansi_escape.sub("", text.strip())))

App.UTILS_CSS += """
:root {
    --window-bg-color: #fafafb;
    --dim-opacity: 55%;
    --card-bg-color: #ffffff; --card-fg-color: rgb(0 0 6 / 80%); --card-shade-color: rgb(0 0 6 / 7%);
    --blue-1: #99c1f1; --blue-2: #62a0ea; --blue-3: #3584e4; --blue-4: #1c71d8; --blue-5: #1a5fb4;
    --green-1: #8ff0a4; --green-2: #57e389; --green-3: #33d17a; --green-4: #2ec27e; --green-5: #26a269;
    --yellow-1: #f9f06b; --yellow-2: #f8e45c; --yellow-3: #f6d32d; --yellow-4: #f5c211; --yellow-5: #e5a50a;
    --orange-1: #ffbe6f; --orange-2: #ffa348; --orange-3: #ff7800; --orange-4: #e66100; --orange-5: #c64600;
    --red-1: #f66151; --red-2: #ed333b; --red-3: #e01b24; --red-4: #c01c28; --red-5: #a51d2d;
    --purple-1: #dc8add; --purple-2: #c061cb; --purple-3: #9141ac; --purple-4: #813d9c; --purple-5: #613583;
    --brown-1: #cdab8f; --brown-2: #b5835a; --brown-3: #986a44; --brown-4: #865e3c; --brown-5: #63452c;
    --light-1: #ffffff; --light-2: #f6f5f4; --light-3: #deddda; --light-4: #c0bfbc; --light-5: #9a9996;
    --dark-1: #77767b; --dark-2: #5e5c64; --dark-3: #3d3846; --dark-4: #241f31; --dark-5: #000000;
}

@media (prefers-color-scheme: dark) {
    :root {
        --window-bg-color: #222226;
        --card-bg-color: rgb(255 255 255 / 8%); --card-fg-color: #ffffff; --card-shade-color: rgb(255 255 255 / 8%);
    }
}

headerbar > box > box { border-spacing: 6px; padding: 0px 6px; }
toolbarview > revealer > box { padding: 3px 0px; }

button {
    outline: 0 solid transparent;
    outline-offset: 4px;
    transition: outline-color 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94), outline-width 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94), outline-offset 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94);
}

button:focus-within { outline-color: color-mix(in srgb, var(--accent-color) 50%, transparent); outline-width: 2px; outline-offset: -2px; }

.log listview { background: none; }
.log row { padding: 0px; }
.log row box { padding: 4px; border-spacing: 4px; }
.log .time,
.log .message { font-size: 18px; }
.log .time { font-weight: bold; }
.log #error { color: var(--error-color); font-weight: bold; }

:root { --color-1: var(--window-bg-color); --color-2: var(--window-bg-color); --color-3: var(--window-bg-color); }
masonry { margin: 10px; }
.entry-prompt entry text { margin: 12px 5px 12px 5px; }
.log textview,
.entry-prompt textview { background: color-mix(in srgb, var(--window-fg-color) 8%, transparent); border-radius: 10px; padding: 12px; font-size: 16px; }
.entry-prompt .message-area  { border-spacing: 16px; }
media picture, masonry media, masonry picture { border-radius: 13px; }
media scrolledwindow picture { border-radius: 0px; }

media-controls { border-radius: 10px; margin: 6px; padding: 6px; background: var(--card-bg-color); border-spacing: 6px; }
media-controls > scale { padding: 6px 0px; }
media > media-controls.dark-blur-background { opacity: 0; transition: opacity 0.5s; }
media > media-controls.dark-blur-background:hover { opacity: 1; }

.blur-background { color: white; background: transparent; backdrop-filter: blur(20px) brightness(0.6); }
@media (prefers-color-scheme: dark) {
    .blur-background { backdrop-filter: blur(20px) brightness(0.9); }
}

.dark-blur-background { color:white; background: transparent; backdrop-filter: blur(20px) brightness(0.6); }

.toolbar-fullscreen toolbarview > revealer:not(.active).dark-blur-background { opacity: 0; }

drag-tag { background: color-mix(in srgb, var(--window-fg-color) 20%, transparent); color: inherit; border-radius: 99px; padding: 6px 12px 6px 12px; }
row.tags:first-child > button { border-radius: 12px 12px 0px 0px; }
row.tags:last-child > button { border-radius: 0px 0px 12px 12px; }
row.tags:only-child > button { border-radius: 12px; }
row.tags { padding: 0px; }
row.tags > button { padding: 0px; border-radius: 0px; min-height: 52px; }
row.tags > button > box { border-spacing: 8px; }
row.tags.drag-move wrap-box { box-shadow: none; }
row.tags wrap-box { padding: 9px; }
tag { background: color-mix(in srgb, var(--window-fg-color) 10%, transparent); color: inherit; border-radius: 99px; padding-left: 10px; }
tag remove { margin: 4px; padding: 4px; border-radius: 100px; }
tag,
tag remove { outline: 0 solid transparent; transition: outline-color 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94), outline-width 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94), outline-offset 200ms cubic-bezier(0.25, 0.46, 0.45, 0.94), background-color 200ms; }
tag remove:hover { background: color-mix(in srgb, var(--window-fg-color) 10%, transparent); }
tag:focus,
tag remove:focus { outline-color: color-mix(in srgb, var(--accent-color) 50%, transparent); outline-width: 2px; outline-offset: -2px; }

row.text { padding: 0px; min-height: 54px; }
row.text textview { padding: 14px; font-size: 16px; }
row.text placeholder { transition: all 0.2s; opacity: var(--dim-opacity); }
row.text.has-text placeholder,
row.text.focused placeholder { opacity: 0; }

menu-spin-row { padding: 0px 3px 0px 12px; }
menu-spin-row spinbutton { background: none; }
menu-spin-row spinbutton button { border: none; }
menu-color-row,
menu-font-row { padding: 0px 2px 0px 12px; }
menu-color-row button,
menu-font-row button { background: none; }

row.destructive-action { background: var(--destructive-bg-color); color: white; }

bar-chart { background: none; border-spacing: 4px; }
bar-chart > row { padding: 0px; }
bar-chart > row > bar { background: var(--accent-color); min-width: 30px; }
bar-chart > row:nth-child(even) > bar { opacity: 0.5; }

calendar-heatmap { border-spacing: 4px; }
calendar-heatmap child { padding: 0px; }
calendar-heatmap .day,
calendar-heatmap .pad,
calendar-heatmap .empty { min-height: 16px; min-width: 16px; border-radius: 4px; }
calendar-heatmap .day { background: var(--accent-bg-color); }
calendar-heatmap .empty { background: var(--shade-color); }

donut-chart { min-height: 300px; min-width: 300px; }
donut-chart-legend { border-spacing: 6px; padding: 6px; }
donut-chart-legend item { border-spacing: 4px; }
donut-chart-legend color { min-height: 18px; min-width: 18px; border-radius: 100%; }

preferencesgroup { border-spacing: 6px; }
preferencesgroup > box.header { min-height: 34px; }

row.action { padding: 9px 12px; min-height: 36px; }

row.color colorbutton,
row.color colorbutton > button > colorswatch,
row.color colorbutton > button { padding: 0px; min-width: 0px; min-height: 0px; background: none; }
row.color colorbutton > button > colorswatch { border-radius: 100%; min-height: 38px; }
row.color button.color { border-radius: 100%; }

row.spin spinbutton { border-spacing: 4px; }
row.spin spinbutton text { padding: 0px 2px 0px 0px; min-width: 0px; }
row.combo dropdown button { padding: 0px; background: none; font-weight: normal; }

row.entry { padding: 10px 14px; min-height: 34px; }
row.entry placeholder { transition: all 0.2s; opacity: var(--dim-opacity); }
row.entry textview { background: none; padding: 0px; border-radius: 0px; border: none; }
row.entry.has-title.has-text textview,
row.entry.has-title.focused textview { margin-top: 12px; }
row.entry.has-title.has-text :not(textview) > text,
row.entry.has-title.focused :not(textview) > text { margin-top: 14px; }
row.entry.has-title.has-text placeholder,
row.entry.has-title.focused placeholder { font-size: 12px;  }
row.entry .suffixes { border-spacing: 6px; }
row.entry .suffixes button.flat { background: none; }

button.timed { color: var(--accent-color); }
button.timed > widget { margin: 8px; }
.log textview { margin: 6px; }

box.groups { border-spacing: 24px; padding: 2px 24px 24px 24px; }

window.alert.dialog-window,
window.alert { min-height: 0px; }

.autocomplete scrolledwindow scrollbar,
.autocomplete listview { padding: 0px; }
.autocomplete listview row { margin: 0px 0px 2px 0px; }
.autocomplete listview row:only-child,
.autocomplete listview row:last-child { margin: 0px; }

toolbarview > revealer > windowhandle > box { padding: 3px 0px; }
toggle-group { border-spacing: 2px; }
toggle-group:not(.icons) > toggle > box { border-spacing: 6px; }
toggle-group:not(.icons) > toggle { padding: 0px 10px; }

status-page { padding: 0px 10px; }
status-page image.icon { padding-bottom: 10px; -gtk-icon-size: 128px; color: color-mix(in srgb, currentColor 55%, transparent); }
status-page .description { padding-top: 14px; }

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes spin-icon {
  to {
    -gtk-icon-transform: rotate(360deg);
  }
}

.spinner,
.spinner image { -gtk-icon-size: 70px; transform-origin: center; animation: spin-icon 1s linear infinite; }
.spinner image { transform: scale(0.7); }

media image.spinner { min-height: 400px; }
media avatar image.spinner { transform: scale(0.4); min-height: 0px; }
row image.spinner { -gtk-icon-size: 24px; }

.about .main-page { margin-top: 12px; }
.about .groups { padding: 0px 10px; border-spacing: 18px; }
.about .app-version { margin: 10px 0px 18px 0px; }
.about .description { padding: 4px 0px 0px 0px; }
.shortcuts .navigation-box { margin-top: 10px; }
.shortcuts .navigation-box .toggle { border-radius: 99px; padding: 3px 12px; }
.prompt windowhandle .title-3 { padding: 0px 10px; }

stacksidebar row { padding: 3px 8px; }
overlay-split-view > revealer > :only-child,
overlay-split-view > paned > :last-child { transition: all 0.25s; }
overlay-split-view paned > :first-child:not(separator):not(:only-child) { background-color: var(--sidebar-bg-color); }
overlay-split-view.collapsed.show-sidebar > revealer > :only-child { background: var(--window-bg-color); box-shadow: 0px 0px 200px rgb(70, 70, 70); }
@media (prefers-color-scheme: dark) {
     overlay-split-view.collapsed.show-sidebar > revealer > :only-child { box-shadow: 0px 0px 180px rgb(10, 10, 10); }
}
dialog > :first-child { background: var(--window-bg-color); border-radius: 15px; }
dialog { background: alpha(black, 0.2); transition: all 0.3s; }

tab > box > image.spinner { -gtk-icon-size: 16px; }
tabbox > tab .tab-close-button { opacity: 0; transition: all 0.3s; border-radius: 100%; min-width: 0px; min-height: 0px; padding: 4px 4px; margin-right: 2px; backdrop-filter: blur(10px); }
tabbox > tab:hover .tab-close-button,
tabbox > tab:selected .tab-close-button { opacity: 1; }
tabbox > tab {
  margin-left: -3px;
  border-left: 3px solid transparent;
  border-top-left-radius: 12px 9px;
  border-bottom-left-radius: 12px 9px;
  background-image: linear-gradient(transparent, transparent), none;
  background-size: 1px 76%, auto;
  background-position: left center;
  background-repeat: no-repeat;
  background-origin: border-box;
  background-clip: border-box, padding-box;
  transition: background-color 200ms, background-image 200ms;
  min-height: 26px;
  padding: 4px;
}
tabbox > tab > box { padding: 0px 4px; border-spacing: 4px; }
tabbox > tab.dragging { backdrop-filter: blur(10px); }
tabbox > tab:not(:selected):not(:hover) + tab:not(:selected):not(:hover) {
  border-top-left-radius: 0;
  border-bottom-left-radius: 0;
  background-image: linear-gradient(alpha(currentColor, .2), alpha(currentColor, .2)), none;
}
tabbox { min-height: 34px; padding: 3px 0px; }

taboverview > .child { background: var(--window-bg-color); }
taboverview > .overview { background: var(--overview-bg-color); }
taboverview > .overview .new-tab-button > box { border-spacing: 8px; }
tabthumbnail overlay > button { padding: 0px; }
tabthumbnail overlay > button:first-child { border-radius: 13px; }
tabthumbnail overlay > button.circular { margin: 4px 4px 4px 4px; padding: 0px; min-width: 0px; min-height: 0px; }
tabthumbnail overlay > button.circular image { min-width: 0px; min-height: 0px; }
tabthumbnail overlay picture { background: var(--window-bg-color); }
tabthumbnail .title { border-spacing: 4px; }
tabthumbnail image.spinner { -gtk-icon-size: 16px; }
""".strip()