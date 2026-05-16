from channels.generic.websocket import AsyncJsonWebsocketConsumer


class PipelineGlobalConsumer(AsyncJsonWebsocketConsumer):
    """
    Single global stream.
    Every client connected here will receive ALL pipeline item events,
    regardless of which pipeline they belong to.
    """

    async def connect(self):
        self.group_name = "pipeline_items_global"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def pipeline_item_event(self, event):
        """
        Called via group_send(type="pipeline_item_event").
        """
        await self.send_json(event["payload"])
