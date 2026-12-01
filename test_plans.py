import unittest
from datetime import date,time
import event_db
from fastapi import HTTPException
from pydantic import ValidationError
from backend.plans import PlanInput,ItemPatch,validate_visit,validate_item


class PlanChecks(unittest.TestCase):
    def test_fixed_local_date_and_slot(self):
        event={'experience_type':'scheduled','starts_at':'2026-11-28T01:00:00+00:00',
            'start_date':'2026-11-27','end_date':None,'all_day':False,'time_zone':'America/New_York'}
        validate_visit(event,date(2026,11,27),'evening')
        validate_visit(event,date(2026,11,27),'unscheduled')
        with self.assertRaises(HTTPException):validate_visit(event,date(2026,11,28),'evening')
        with self.assertRaises(HTTPException):validate_visit(event,date(2026,11,27),'morning')

    def test_exhibition_all_day_and_ongoing_bounds(self):
        exhibit={'experience_type':'limited_time','start_date':'2026-11-20','end_date':'2026-11-29'}
        validate_visit(exhibit,date(2026,11,29),'afternoon')
        with self.assertRaises(HTTPException):validate_visit(exhibit,date(2026,11,30),'afternoon')
        all_day={**exhibit,'experience_type':'scheduled','all_day':True}
        with self.assertRaises(HTTPException):validate_visit(all_day,date(2026,11,29),'unscheduled')
        ongoing={**exhibit,'experience_type':'ongoing'}
        validate_visit(ongoing,date(2026,11,22),'unscheduled')
        with self.assertRaises(HTTPException):validate_visit(ongoing,date(2026,11,19),'unscheduled')

    def test_plan_and_custom_input_validation(self):
        with self.assertRaises(ValidationError):PlanInput(name=' ',start_date='2026-11-20',end_date='2026-11-21')
        with self.assertRaises(ValidationError):PlanInput(name='Range',start_date='2026-11-21',end_date='2026-11-20')
        with self.assertRaises(ValidationError):ItemPatch(event_id='changed')
        plan={'start_date':date(2026,11,20),'end_date':date(2026,11,21)}
        item={'kind':'custom','title':'Dinner','visit_date':date(2026,11,20),'slot':'evening','custom_time':time(19,30)}
        validate_item(plan,item)
        with self.assertRaises(HTTPException):validate_item(plan,{**item,'visit_date':date(2026,11,22)})


if __name__=='__main__':unittest.main()
