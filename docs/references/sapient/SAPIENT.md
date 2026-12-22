# SAPIENT (BSI Flex 335)

Protobuf messages between sensor or effector nodes and a fusion node. The code decodes nine message types and encodes detection reports and registration acknowledgements.

## Sources

| Source | Version | Licence |
|---|---|---|
| [dstl/SAPIENT-Proto-Files](https://github.com/dstl/SAPIENT-Proto-Files), copied to [`sapient_msg/`](../../../transformer/protocols/vendors/sapient/sapient_msg/) | BSI Flex 335 v2.0 | Apache-2.0 |

Do not edit the copied `.proto` files. Copy them again from the source.

## Confidence

Specification file: the decoder is a hand-written protobuf reader that follows the `.proto` field numbers. Encoding uses the generated classes
(the acknowledgement is encoded by hand). It is not tested with a third-party SAPIENT sensor.

## Facts the code does not make obvious

- ENU velocity has no unit in the detection message. The unit comes from the node's registration, so the decoder needs the registration first.
- A node id is a label, not a credential. Control who may publish on your router.
