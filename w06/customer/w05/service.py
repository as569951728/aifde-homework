"""One Qinghe factory shared by the direct tool and Agent runtime."""
import importlib.util
from pathlib import Path
from fde_product.w05.records import sha
path=Path(__file__).with_name('integrated_service.py')
spec=importlib.util.spec_from_file_location('qinghe_service_'+sha(path),path)
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
IntegratedService=module.IntegratedService

def create_service(context):return IntegratedService(context)
