"""Load the standalone DLMS client without importing the Home Assistant entrypoint."""

from pathlib import Path
import sys
import types

package = types.ModuleType("dlms_under_test")
package.__path__ = [str(Path(__file__).parents[2] / "custom_components" / "itron_dlms")]
sys.modules["dlms_under_test"] = package
