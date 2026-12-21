"""Isolated settings and data for each part of the same installed plugin."""
from threading import Event


class Feature:
    def __init__(self, owner, prefix):
        self.owner = owner
        self.prefix = prefix + "_"
        self.chain = owner.chain
        self.systemconfig = owner.systemconfig
        self.systemmessage = owner.systemmessage
        self.post_message = owner.post_message
        self._event = Event()

    def get_data(self, key):
        return self.owner.get_data(self.prefix + key)

    def save_data(self, key, value):
        self.owner.save_data(self.prefix + key, value)

    def update_config(self, config):
        self.owner.patch_settings(self.prefix, config)
