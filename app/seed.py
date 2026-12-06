"""建表与演示种子数据。"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, clock
from .db import Base, get_engine
from .models import Cabinet, Device
from .services import ledger, simulator


def init_db(seed: bool = True) -> None:
    engine = get_engine()
    Base.metadata.create_all(engine)
    if seed:
        from .db import SessionLocal

        db: Session = SessionLocal()
        try:
            existing = db.execute(select(Cabinet)).first()
            if existing is None:
                seed_at = clock.now_naive()
                for cabinet_no, item_no in config.SEED_CABINETS:
                    cabinet = Cabinet(cabinet_no=cabinet_no, current_item_no=item_no,
                                      is_open=True, created_at=seed_at)
                    db.add(cabinet)
                    db.add(Device(cabinet_no=cabinet_no, generation=0, displayed_item=item_no))
                    sim = simulator.ensure_sim_device(db, cabinet_no)
                    sim.sim_display = item_no
                    db.flush()
                    # 种子柜况：从建库起即为“开放且柜账为初始展品”
                    ledger.record(db, cabinet_no, is_open=True, item_no=item_no,
                                  reason="seed", effective_at=seed_at)
                db.commit()
            else:
                # 旧库升级：为已有展柜补柜台账基线，保证参观计时有据可依
                for cabinet in db.execute(select(Cabinet)).scalars():
                    ledger.ensure_initial(db, cabinet)
                db.commit()
        finally:
            db.close()
