// Table view: a phone-friendly page that fear_server.py shares on the local
// network while the "table-view" setting is on. The extension mirrors the
// setting into ~/.config/fear-tracker/table.json, which the server watches.
// Shared format with server/fearstate.py (read_table_config); keep in sync.

import Gio from 'gi://Gio';

export const DEFAULT_TABLE_PORT = 8766;

/**
 * This machine's IPv4 address on the network with the default route, or null.
 * Connecting a UDP socket only picks a route; it sends nothing.
 */
export function lanAddress() {
    let socket = null;
    try {
        socket = Gio.Socket.new(Gio.SocketFamily.IPV4, Gio.SocketType.DATAGRAM,
            Gio.SocketProtocol.UDP);
        socket.connect(Gio.InetSocketAddress.new_from_string('192.0.2.1', 9), null);
        return socket.get_local_address().get_address().to_string();
    } catch {
        return null;
    } finally {
        socket?.close();
    }
}

/** @param {number} port */
export function tableUrl(port) {
    return `http://${lanAddress() ?? '<this-computer-ip>'}:${port}/`;
}
