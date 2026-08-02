class SuspectPortRouter:
    def __init__(self, addresses):
        self.addresses = addresses
        self.suspect_to_port = {}
        self.free_ports = set(addresses)

    def assign(self, suspect_id):
        if suspect_id in self.suspect_to_port:
            return self.suspect_to_port[suspect_id]

        if not self.free_ports:
            raise RuntimeError("No free backend ports available")

        address = self.free_ports.pop()
        self.suspect_to_port[suspect_id] = address
        return address

    def release(self, suspect_id):
        if suspect_id in self.suspect_to_port:
            address = self.suspect_to_port.pop(suspect_id)
            self.free_ports.add(address)

    def clear_all(self):
        self.free_ports = set(self.addresses)
        self.suspect_to_port.clear()

    def get_address(self, suspect_id):
        return self.suspect_to_port.get(suspect_id)

    def all_ports(self):
        return list(self.addresses)
