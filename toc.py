"""Give a built superbundle's table of contents a deterministic tag.

Rime writes every non-CAS superbundle's toc with `tag = Guid.NewGuid()`
(RimeLib.Content.Frostbite2_0/Building/SuperbundleSerializer.cs), and `build_sb` has no argument to
set it. That one random guid is the ONLY difference between two builds of identical input: the .sb
files come out byte-identical, the .toc files differ in exactly these 16 bytes. So the generator sets
it, derived from the superbundle name, and two builds of the same saves are identical files.

The tag identifies a toc; the engine does not derive anything from its value.

Layout this relies on, checked rather than assumed (a mismatch raises instead of corrupting a toc):

	0x000  00 D1 CE 01            toc magic: signed-format header, payload NOT obfuscated
	0x004  ... 0x22C              signature + key area (unused, zeros / filler)
	0x22C  82 <uleb128 size>      the layout DbObject (object type 0x02, 0x80 = anonymous)
	       0F 't' 'a' 'g' 00      its first field: type 0x0F (Guid) named "tag"
	       <16 bytes>             the tag
"""
import uuid

MAGIC = b'\x00\xd1\xce\x01'
PAYLOAD_OFFSET = 0x22C
TAG_FIELD = b'\x0ftag\x00'

# Namespace for toc tags; uuid5(this, lowercase superbundle name).
TAG_NS = uuid.UUID('9e0c5f2a-7b41-4d38-a6f0-2c8d1e5b7a93')


def tag_for(superbundle_name: str) -> bytes:
	# Frostbite stores a Guid in its in-memory (little-endian first three groups) layout, the same
	# order .NET's Guid.ToByteArray uses.
	return uuid.uuid5(TAG_NS, superbundle_name.lower()).bytes_le


def _uleb128(data: bytes, offset: int):
	value = shift = 0
	while True:
		byte = data[offset]
		offset += 1
		value |= (byte & 0x7F) << shift
		if not byte & 0x80:
			return value, offset
		shift += 7


def tag_offset(data: bytes) -> int:
	if data[:4] != MAGIC:
		raise ValueError('not an unobfuscated Frostbite 2 toc (magic %s)' % data[:4].hex())
	if data[PAYLOAD_OFFSET] != 0x82:
		raise ValueError('toc payload is not an anonymous DbObject (0x%02x)' % data[PAYLOAD_OFFSET])
	_, offset = _uleb128(data, PAYLOAD_OFFSET + 1)
	if data[offset:offset + len(TAG_FIELD)] != TAG_FIELD:
		raise ValueError('toc layout does not start with a Guid field named "tag" -- has Rime changed its '
						 'superbundle layout? (found %r)' % data[offset:offset + len(TAG_FIELD)])
	return offset + len(TAG_FIELD)


def set_deterministic_tag(toc_path: str, superbundle_name: str) -> None:
	with open(toc_path, 'rb') as f:
		data = bytearray(f.read())

	offset = tag_offset(bytes(data))
	data[offset:offset + 16] = tag_for(superbundle_name)

	with open(toc_path, 'wb') as f:
		f.write(bytes(data))


def read_tag(toc_path: str) -> uuid.UUID:
	with open(toc_path, 'rb') as f:
		data = f.read()
	offset = tag_offset(data)
	return uuid.UUID(bytes_le=data[offset:offset + 16])
